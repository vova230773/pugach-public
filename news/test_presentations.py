import json
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pptx import Presentation

from news.models import UserNews, NewsNote, RSSNewsItem, RSSSource, TelegramChannel, TelegramNewsItem
from news.journals import copy_to_presentations
from news.forms import PresentationNewsForm
from users.models import User


class PresentationJournalTests(TestCase):
    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.media.cleanup)
        self.addCleanup(self.settings_override.disable)
        self.user = User.objects.create_user(username="presenter", password="SafePassword123!")
        self.user.user_permissions.add(Permission.objects.get(codename="can_use_news_journal"))
        self.client.force_login(self.user)
        self.main = self.article("MAIN_ONLY", UserNews.MAIN)
        self.presentation = self.article("PRESENTATION_ONLY", UserNews.PRESENTATIONS)

    def article(self, title, kind):
        return UserNews.objects.create(title=title, original_url="https://example.com/" + title,
            sentence_summary="Main summary" if kind == UserNews.MAIN else "",
            paragraph_summary="Опис події з деталями.", journal_kind=kind,
            created_by=self.user, updated_by=self.user)

    def test_journals_are_separate_and_render_expected_controls(self):
        response = self.client.get(reverse("news:presentation_journal"))
        self.assertContains(response, "PRESENTATION_ONLY")
        self.assertNotContains(response, "MAIN_ONLY")
        for label in ("Коротке / широке", "Вивести Word", "Вивести PDF", "Word: короткі описи"):
            self.assertNotContains(response, label)
        self.assertContains(response, "presentation-news-banner")
        self.assertContains(response, reverse("news:presentation_export"))
        response = self.client.get(reverse("news:journal"))
        self.assertContains(response, "MAIN_ONLY")
        self.assertNotContains(response, "PRESENTATION_ONLY")
        self.assertContains(response, "Вивести Word")
        self.assertContains(response, "Копіювати вибрані до презентацій")

    def test_create_without_unused_fields_and_handle_duplicate_url(self):
        url = reverse("news:presentation_article_create")
        response = self.client.get(url)
        self.assertNotContains(response, 'id="id_country"')
        self.assertNotContains(response, 'id="id_sentence_summary"')
        self.assertNotContains(response, 'id="export-word-button"')
        self.assertContains(response, "file-input-uk.js")
        response = self.client.post(url, {"title": "NEW", "paragraph_summary": "Новий опис",
            "original_url": "https://example.com/new", "event_time": "Вранці", "country": "Ignored", "sentence_summary": "Ignored"})
        self.assertRedirects(response, reverse("news:presentation_journal"))
        article = UserNews.objects.get(title="NEW")
        self.assertEqual(article.journal_kind, UserNews.PRESENTATIONS)
        self.assertEqual((article.country, article.sentence_summary), ("", ""))
        # Duplicate links produce a form error rather than an IntegrityError.
        response = self.client.post(url, {"title": "DUP", "paragraph_summary": "Опис", "original_url": article.original_url})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(UserNews.objects.filter(title="DUP").exists())

    def test_cross_journal_card_and_write_endpoints_reject_wrong_ids(self):
        for route in ("article_edit", "article_edit_lease", "delete_article", "move_article", "note_create", "rate_article"):
            for prefix, article in (("presentation_", self.main), ("", self.presentation)):
                url = reverse("news:" + prefix + route, args=[article.pk])
                response = self.client.get(url) if route == "article_edit" else self.client.post(url, {})
                self.assertEqual(response.status_code, 404, (route, prefix))
        self.assertEqual(UserNews.objects.count(), 2)

    def test_bulk_delete_and_lock_are_isolated(self):
        url = reverse("news:presentation_bulk_action")
        self.client.post(url, {"action": "lock", "selected_articles": [self.main.pk, self.presentation.pk]})
        self.main.refresh_from_db();self.presentation.refresh_from_db()
        self.assertFalse(self.main.is_editing_locked)
        self.assertTrue(self.presentation.is_editing_locked)
        self.client.post(url, {"action": "delete", "selected_articles": [self.main.pk, self.presentation.pk]})
        self.assertTrue(UserNews.objects.filter(pk=self.main.pk).exists())
        self.assertFalse(UserNews.objects.filter(pk=self.presentation.pk).exists())

    def test_copy_is_independent_and_idempotent_with_notes_and_files(self):
        self.main.attachment.save("source.txt", ContentFile(b"independent document"))
        self.main.source_photo.save("source.png", ContentFile(b"independent image"))
        NewsNote.objects.create(article=self.main, author=self.user, text="Примітка джерела")
        clone = copy_to_presentations(self.main, self.user)
        self.assertIsNone(copy_to_presentations(self.main, self.user))
        self.assertEqual((clone.country, clone.sentence_summary), ("", ""))
        self.assertNotEqual(clone.attachment.name, self.main.attachment.name)
        self.assertNotEqual(clone.source_photo.name, self.main.source_photo.name)
        self.assertEqual(clone.notes.get().text, "Примітка джерела")
        clone.title = "CHANGED";clone.save()
        self.main.refresh_from_db();self.assertEqual(self.main.title, "MAIN_ONLY")
        self.main.attachment.delete();self.main.source_photo.delete();self.main.delete()
        self.assertTrue(clone.attachment.storage.exists(clone.attachment.name))
        self.assertTrue(clone.source_photo.storage.exists(clone.source_photo.name))

    def test_copy_button_uses_main_selection_and_keeps_source(self):
        self.client.post(reverse("news:bulk_action"), {"action": "copy_to_presentations",
            "selected_articles": [self.main.pk, self.presentation.pk]})
        self.assertEqual(UserNews.objects.filter(original_url=self.main.original_url).count(), 2)
        self.assertTrue(UserNews.objects.filter(pk=self.main.pk).exists())

    def test_rss_and_telegram_transfer_deduplicate_only_target_and_preserve_sources(self):
        source = RSSSource.objects.create(name="RSS", feed_url="https://example.com/feed")
        item = RSSNewsItem.objects.create(source=source, item_uid="rss-test", link=self.main.original_url,
            title="RSS title", description="RSS description", is_selected=True)
        url = reverse("news:rss_transfer_to_presentations")
        response = self.client.post(url, {"rss_item_ids": [item.pk]})
        self.assertEqual(response.json()["created"], 1)
        self.assertEqual(self.client.post(url, {"rss_item_ids": [item.pk]}).json()["existed"], 1)
        item.refresh_from_db();self.assertFalse(item.is_selected)
        channel = TelegramChannel.objects.create(name="TG", channel_url="https://t.me/testchannel")
        item = TelegramNewsItem.objects.create(channel=channel, message_id=1, title="TG title",
            text="TG text", link="https://t.me/testchannel/1", is_selected=True, published_at=timezone.now())
        self.client.post(reverse("news:telegram_transfer_to_presentations"), {"item_ids": [item.pk]})
        self.assertTrue(TelegramNewsItem.objects.filter(pk=item.pk).exists())
        article = UserNews.objects.get(journal_kind=UserNews.PRESENTATIONS, original_url=item.link)
        self.assertEqual(article.paragraph_summary, "TG text")
        # The old inbox transfer must still create a separate main-journal copy.
        self.client.post(reverse("news:telegram_transfer_selected"), {"item_ids": [item.pk]})
        self.assertEqual(UserNews.objects.filter(original_url=item.link).count(), 2)

    @patch("news.views.process_news_fields", return_value=({"title": "AI title", "paragraph_summary": "AI paragraph"}, ""))
    def test_single_ai_uses_presentation_mode(self, process):
        response = self.client.post(reverse("news:presentation_process_source"),
            json.dumps({"original_url": self.presentation.original_url}), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(process.call_args.kwargs["presentation"])

    @patch("news.views.process_news_fields", return_value=({"title": "AI", "paragraph_summary": "AI text", "country": "Wrong", "sentence_summary": "Wrong"}, ""))
    def test_bulk_ai_updates_only_allowed_fields_and_correct_journal(self, process):
        self.presentation.title = "";self.presentation.paragraph_summary = "";self.presentation.save()
        response = self.client.post(reverse("news:presentation_bulk_action"), {"action": "ai_process",
            "selected_articles": [self.presentation.pk, self.main.pk]}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.json()["result"]["total"], 1)
        self.presentation.refresh_from_db();self.main.refresh_from_db()
        self.assertEqual(self.presentation.title, "AI")
        self.assertEqual((self.presentation.country, self.presentation.sentence_summary), ("", ""))
        self.assertEqual(self.main.title, "MAIN_ONLY")
        self.assertTrue(process.call_args.kwargs["presentation"])

    @patch("news.presentation_export.add_article_image")
    def test_export_uses_checked_presentation_articles_in_journal_order(self, image):
        second = self.article("SECOND", UserNews.PRESENTATIONS)
        second.sort_order = 2;second.save()
        response = self.client.post(reverse("news:presentation_export"),
            {"selected_articles": [second.pk, self.main.pk, self.presentation.pk]})
        self.assertEqual(response.status_code, 200)
        deck = Presentation(BytesIO(response.content))
        self.assertEqual(len(deck.slides), 3)
        text = lambda slide: " ".join(shape.text for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("PRESENTATION_ONLY", text(deck.slides[1]))
        self.assertIn("SECOND", text(deck.slides[2]))
        self.assertNotIn("Main summary", " ".join(text(slide) for slide in deck.slides))
        self.assertIn(self.presentation.paragraph_summary, text(deck.slides[1]))

    @patch("news.presentation_export.add_article_image")
    def test_long_text_continues_on_additional_slides(self, image):
        from news.presentation_export import build_selected_short_descriptions_presentation
        self.presentation.paragraph_summary = "Важливий факт. " * 140
        output = build_selected_short_descriptions_presentation([self.presentation], presentation_journal=True)
        deck = Presentation(output)
        self.assertGreater(len(deck.slides), 3)
        full_text = " ".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        self.assertEqual(full_text.count("Важливий факт."), 140)

    def test_permissions_required(self):
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(reverse("news:presentation_journal")).status_code, 403)
        self.assertEqual(self.client.post(reverse("news:rss_transfer_to_presentations"), {}).status_code, 403)

    @override_settings(OPENAI_API_KEY="test")
    @patch("news.ai.requests.post")
    @patch("news.ai.extract_output_text")
    def test_ai_schemas_exclude_removed_fields_and_main_schema_stays_intact(self, extract, post):
        from news.ai import generate_news_fields, run_syntax_control, make_final_news_variant, GENERATED_NEWS_SCHEMA
        paragraph = "Факт із джерела. " * 25
        extract.return_value = json.dumps({"title": "Заголовок", "paragraph_summary": paragraph, "corrections": []})
        for function, args in [(generate_news_fields, ("https://example.com/news", "Source")),
                               (run_syntax_control, ({"title": "Заголовок", "paragraph_summary": paragraph},)),
                               (make_final_news_variant, ("Заголовок", "", paragraph))]:
            result = function(*args, presentation=True)
            payload = post.call_args.kwargs["json"]
            self.assertNotIn("sentence_summary", json.dumps(payload["text"]["format"]["schema"]))
            self.assertNotIn("sentence_summary", json.loads(payload["input"]))
            self.assertNotIn("sentence_summary", result.get("fields", result))
        self.assertIn("sentence_summary", GENERATED_NEWS_SCHEMA["required"])

    def test_edit_lease_notes_and_validation_work_in_presentation_journal(self):
        edit_url = reverse("news:presentation_article_edit", args=[self.presentation.pk])
        response = self.client.get(edit_url)
        self.assertEqual(response.status_code, 200)
        token = response.context["card_edit_token"]
        other = User.objects.create_user(username="other-presenter")
        other.user_permissions.add(Permission.objects.get(codename="can_use_news_journal"))
        self.client.force_login(other)
        response = self.client.get(edit_url)
        self.assertContains(response, "Редагування заборонено")
        self.assertEqual(self.client.post(reverse("news:presentation_delete_article", args=[self.presentation.pk])).status_code, 409)
        self.client.force_login(self.user)
        response = self.client.post(edit_url, {"editing_token": token, "original_url": self.presentation.original_url,
            "title": "", "paragraph_summary": "Збережіть цей опис"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Збережіть цей опис")
        self.assertNotContains(response, 'id="id_country"')
        self.presentation.refresh_from_db()
        token = str(self.presentation.editing_token)
        response = self.client.post(edit_url, {"editing_token": token, "original_url": self.presentation.original_url,
            "title": "Оновлений заголовок", "paragraph_summary": "Оновлений опис"})
        self.assertRedirects(response, reverse("news:presentation_journal"))
        self.presentation.refresh_from_db()
        self.assertIsNone(self.presentation.editing_token)
        self.client.post(reverse("news:presentation_note_create", args=[self.presentation.pk]), {"text": "Нова примітка"})
        self.assertEqual(self.presentation.notes.get().text, "Нова примітка")
        self.assertEqual(self.main.notes.count(), 0)

    def test_reordering_does_not_change_main_journal_order(self):
        second = self.article("MOVE_SECOND", UserNews.PRESENTATIONS)
        second.sort_order = 2;second.save()
        response = self.client.post(reverse("news:presentation_move_article", args=[second.pk]), {"direction": "up"})
        self.assertEqual(response.status_code, 200)
        self.main.refresh_from_db();self.presentation.refresh_from_db();second.refresh_from_db()
        self.assertEqual(self.main.sort_order, 0)
        self.assertLess(second.sort_order, self.presentation.sort_order)

    @patch("news.views.logger.exception")
    def test_failed_file_copy_does_not_abort_other_selected_news(self, log):
        self.main.attachment = "missing/presentation-copy.txt"
        self.main.save()
        good = self.article("GOOD_MAIN_COPY", UserNews.MAIN)
        response = self.client.post(reverse("news:bulk_action"),
            {"action": "copy_to_presentations", "selected_articles": [self.main.pk, good.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(UserNews.objects.filter(journal_kind=UserNews.PRESENTATIONS, original_url=self.main.original_url).exists())
        self.assertTrue(UserNews.objects.filter(journal_kind=UserNews.PRESENTATIONS, original_url=good.original_url).exists())
        self.assertTrue(UserNews.objects.filter(pk=self.main.pk).exists())
