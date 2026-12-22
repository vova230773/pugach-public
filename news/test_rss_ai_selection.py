import json
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from news.ai import SyntaxControlError, select_relevant_rss_news
from news.models import RSSNewsItem, RSSSource


def ai_response(value, status="completed"):
    return Mock(json=lambda: {"status": status, "output": [{"content": [
        {"type": "output_text", "text": json.dumps(value)},
    ]}]})


@override_settings(OPENAI_API_KEY="fixture-key", OPENAI_RSS_SELECTION_MODEL="gpt-5.4-nano", OPENAI_REQUEST_TIMEOUT=150)
class RSSSelectionClassifierTests(TestCase):
    items = [
        {"id": 30, "title": "Військові навчання", "description": "Спільні навчання НАТО"},
        {"id": 10, "title": "Парламент ухвалив закон", "description": "Голосування депутатів"},
        {"id": 20, "title": "Футбольний матч", "description": "Результат турніру"},
    ]

    @patch("news.ai.requests.post")
    def test_one_small_model_call_and_displayed_order(self, post):
        post.return_value = ai_response({"selected_ids": [10, 30]})
        self.assertEqual(select_relevant_rss_news(self.items), [30, 10])
        self.assertEqual(post.call_count, 1)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "gpt-5.4-nano")
        self.assertFalse(payload["store"])
        self.assertEqual(json.loads(payload["input"]), self.items)
        self.assertEqual(post.call_args.kwargs["timeout"], 45)
        self.assertNotIn("tools", payload)

    @patch("news.ai.requests.post")
    def test_invalid_or_outside_ids_cannot_change_selection(self, post):
        invalid = [
            {"selected_ids": [999]}, {"selected_ids": [True]}, {"selected_ids": ["10"]},
            {"selected_ids": None}, {}, [],
            {"selected_ids": [], "extra": "unexpected"},
        ]
        for value in invalid:
            with self.subTest(value=value):
                post.return_value = ai_response(value)
                with self.assertRaises(SyntaxControlError):
                    select_relevant_rss_news(self.items)

    @patch("news.ai.requests.post")
    def test_repeated_valid_ids_do_not_fail_or_toggle_twice(self, post):
        post.return_value = ai_response({"selected_ids": [10, 10, 30]})
        self.assertEqual(select_relevant_rss_news(self.items), [30, 10])

    @patch("news.ai.requests.post")
    def test_explicit_people_and_officeholders_are_kept_when_model_omits_them(self, post):
        headlines = [
            "Зеленський відвідав виставку", "Donald Trump plays golf", "Марко Рубіо відкрив ярмарок",
            "Friedrich Merz visits a museum", "Marine Le Pen au salon du livre", "Міністр освіти представив план",
            "Прем’єр Канади прибув на зустріч", "Президент Португалії виступив із заявою",
            "Футбол: результати матчів", "Скоро прем’єра фільму", "Президент футбольного клубу обрав тренера",
        ]
        post.return_value = ai_response({"selected_ids": []})
        self.assertEqual(select_relevant_rss_news([
            {"id": i, "title": title, "description": ""} for i, title in enumerate(headlines, 1)
        ]), list(range(1, 9)))

    @patch("news.ai.requests.post")
    def test_no_match_is_valid(self, post):
        post.return_value = ai_response({"selected_ids": []})
        self.assertEqual(select_relevant_rss_news(self.items), [])

    @patch("news.ai.requests.post")
    def test_missing_key_and_oversized_batch_make_no_request(self, post):
        with self.settings(OPENAI_API_KEY=""), self.assertRaises(SyntaxControlError):
            select_relevant_rss_news(self.items)
        for items in [[], self.items * 17]:
            with self.assertRaises(SyntaxControlError):
                select_relevant_rss_news(items)
        post.assert_not_called()

    @patch("news.ai.requests.post")
    def test_timeout_http_error_and_incomplete_response_fail_closed(self, post):
        for error in [requests.Timeout(), requests.HTTPError()]:
            post.side_effect = error
            with self.assertRaises(SyntaxControlError):
                select_relevant_rss_news(self.items)
        post.side_effect = None
        post.return_value = ai_response({"selected_ids": [30]}, status="incomplete")
        with self.assertRaises(SyntaxControlError):
            select_relevant_rss_news(self.items)

    @patch("news.ai.requests.post")
    def test_html_and_long_feed_content_are_bounded_data(self, post):
        post.return_value = ai_response({"selected_ids": []})
        select_relevant_rss_news([{"id": 1, "title": "<b>" + "т" * 800 + "</b>", "description": "<p>" + "д" * 5000 + "</p>"}])
        value = json.loads(post.call_args.kwargs["json"]["input"])[0]
        self.assertEqual(len(value["title"]), 500)
        self.assertEqual(len(value["description"]), 2000)
        self.assertNotIn("<", value["description"])


class RSSSelectionViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="rss-selector")
        cls.user.user_permissions.add(Permission.objects.get(codename="can_use_news_journal", content_type__app_label="news"))
        cls.regular = get_user_model().objects.create_user(username="rss-no-access")
        cls.source = RSSSource.objects.create(name="Selection fixture", feed_url="https://example.org/feed.xml")
        cls.items = [RSSNewsItem.objects.create(
            source=cls.source, item_uid=f"ai-selection-{i}", title=f"Новина {i}", description=f"Опис {i}",
            published_at=timezone.now(), is_selected=i in (1, 2),
        ) for i in range(55)]
        cls.inactive_source = RSSSource.objects.create(name="Inactive fixture", feed_url="https://example.org/inactive.xml", is_active=False)
        cls.inactive_item = RSSNewsItem.objects.create(source=cls.inactive_source, item_uid="ai-selection-inactive", title="Inactive")

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("news:rss_ai_select")
        self.ids = [item.pk for item in self.items[:50]]

    @patch("news.views.select_relevant_rss_news")
    def test_first_50_ids_in_visible_order_and_manual_marks_preserved(self, classify):
        classify.return_value = [self.items[0].pk, self.items[1].pk]
        ordered = list(reversed(self.ids))
        response = self.client.post(self.url, {"rss_item_ids": ordered})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["processed"], 50)
        self.assertEqual(response.json()["matched"], 2)
        self.assertEqual(response.json()["newly_selected"], 1)
        self.assertEqual([item["id"] for item in classify.call_args.args[0]], ordered)
        for index in [0, 1, 2]:
            self.items[index].refresh_from_db()
            self.assertTrue(self.items[index].is_selected)
        self.assertFalse(RSSNewsItem.objects.filter(pk__in=[x.pk for x in self.items[50:]], is_selected=True).exists())
        # A fresh GET sees the persisted marks, not just a visual DOM change.
        page = self.client.get(reverse("news:rss_journal"), {"source": self.source.pk, "keywords": ""})
        self.assertContains(page, 'id="rss-ai-select"')
        self.assertContains(page, "ШІ: відібрати новини сторінки")
        self.assertTrue(next(x for x in page.context["items"] if x.pk == self.items[0].pk).is_selected)

    @patch("news.views.select_relevant_rss_news")
    def test_invalid_missing_inactive_and_over_limit_ids_do_not_call_ai(self, classify):
        cases = [([], 400), (["abc"], 400), ([-1], 400), ([2**80], 400),
                 ([999999999], 409), ([self.inactive_item.pk], 409), ([x.pk for x in self.items[:51]], 400)]
        for ids, status in cases:
            with self.subTest(ids=ids):
                self.assertEqual(self.client.post(self.url, {"rss_item_ids": ids}).status_code, status)
        classify.assert_not_called()

    @patch("news.views.select_relevant_rss_news", side_effect=SyntaxControlError("ШІ недоступний"))
    def test_ai_failure_leaves_all_marks_unchanged(self, classify):
        before = list(RSSNewsItem.objects.order_by("pk").values_list("pk", "is_selected"))
        self.assertEqual(self.client.post(self.url, {"rss_item_ids": self.ids}).status_code, 502)
        self.assertEqual(list(RSSNewsItem.objects.order_by("pk").values_list("pk", "is_selected")), before)

    @patch("news.views.select_relevant_rss_news", return_value=[])
    def test_no_match_keeps_marks_and_previous_undo(self, classify):
        session = self.client.session
        session["news_rss_last_undo"] = {"type": "selection", "item_id": self.items[1].pk, "old": False}
        session.save()
        response = self.client.post(self.url, {"rss_item_ids": self.ids})
        self.assertEqual(response.json()["newly_selected"], 0)
        self.assertEqual(self.client.session["news_rss_last_undo"]["type"], "selection")
        self.assertEqual(RSSNewsItem.objects.filter(pk__in=self.ids, is_selected=True).count(), 2)

    @patch("news.views.select_relevant_rss_news")
    def test_undo_removes_only_new_ai_marks(self, classify):
        classify.return_value = [self.items[0].pk, self.items[1].pk, self.items[3].pk]
        self.assertEqual(self.client.post(self.url, {"rss_item_ids": self.ids}).status_code, 200)
        self.assertEqual(self.client.post(reverse("news:rss_undo")).json()["restored"], 2)
        self.assertEqual(set(RSSNewsItem.objects.filter(pk__in=self.ids, is_selected=True).values_list("pk", flat=True)), {self.items[1].pk, self.items[2].pk})

    @patch("news.views.select_relevant_rss_news")
    def test_all_page_batches_share_one_undo_and_include_the_last_items(self, classify):
        run = "890cedb4-7092-4256-a99b-433152d1fc93"
        classify.side_effect = [[self.items[0].pk], [self.items[54].pk]]
        first = self.client.post(self.url, {"rss_item_ids": self.ids, "selection_run": run})
        last = self.client.post(self.url, {"rss_item_ids": [x.pk for x in self.items[50:]], "selection_run": run})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(last.status_code, 200)
        self.assertEqual(first.json()["processed"] + last.json()["processed"], 55)
        self.items[54].refresh_from_db()
        self.assertTrue(self.items[54].is_selected)
        self.assertEqual(self.client.post(reverse("news:rss_undo")).json()["restored"], 2)
        self.assertFalse(RSSNewsItem.objects.filter(pk__in=[self.items[0].pk, self.items[54].pk], is_selected=True).exists())

    @patch("news.views.select_relevant_rss_news")
    def test_later_batch_failure_preserves_and_can_undo_completed_batches(self, classify):
        run = "890cedb4-7092-4256-a99b-433152d1fc93"
        classify.side_effect = [[self.items[0].pk], SyntaxControlError("ШІ недоступний")]
        self.client.post(self.url, {"rss_item_ids": self.ids, "selection_run": run})
        result = self.client.post(self.url, {"rss_item_ids": [x.pk for x in self.items[50:]], "selection_run": run})
        self.assertEqual(result.status_code, 502)
        self.items[0].refresh_from_db()
        self.assertTrue(self.items[0].is_selected)
        self.assertEqual(self.client.post(reverse("news:rss_undo")).json()["restored"], 1)

    @patch("news.views.select_relevant_rss_news")
    def test_undo_does_not_overwrite_later_manual_change(self, classify):
        classify.return_value = [self.items[0].pk]
        self.client.post(self.url, {"rss_item_ids": self.ids})
        RSSNewsItem.objects.filter(pk=self.items[0].pk).update(updated_at=timezone.now())
        self.assertEqual(self.client.post(reverse("news:rss_undo")).json()["restored"], 0)

    @patch("news.views.select_relevant_rss_news")
    def test_access_method_and_csrf_are_enforced(self, classify):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, {"rss_item_ids": self.ids}).status_code, 302)
        self.client.force_login(self.regular)
        self.assertEqual(self.client.post(self.url, {"rss_item_ids": self.ids}).status_code, 403)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(self.url, {"rss_item_ids": self.ids}).status_code, 403)
        classify.assert_not_called()
