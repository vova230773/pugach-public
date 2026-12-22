import json
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
import socket
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote
from zipfile import ZipFile

import requests
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm
from pptx import Presentation as PptxPresentation
from core.models import licenss
from django.contrib.auth.models import Group, Permission
from django.apps import apps
from unittest import skipUnless
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from news.ai import (
    GENERATE_NEWS_INSTRUCTIONS,
    OUTPUT_SCHEMA,
    SyntaxControlError,
    SYSTEM_INSTRUCTIONS,
    find_duplicate_news,
    normalize_editorial_style,
    normalize_paragraph_points,
    normalize_title_variants,
    rate_news_importance,
    research_event_time,
    run_field_text_action,
)
from news.forms import UserNewsForm
from news.models import NewsNote, RSSKeywordSet, RSSNewsItem, RSSSource, UserNews
from news.publika import PUBLIKA_FEED_URL, import_publika_news, parse_publika_news_list
from news.rss import RSSItem, collect_rss_items, fetch_source_items, validate_public_feed_url
from news.scheduler import should_start_scheduler
from news.source import SourceFetchError, fetch_article_page, validate_public_url
from news.ukrnet import (
    UKRNET_FEED_URL,
    extract_ukrnet_cluster_items,
    extract_ukrnet_cluster_original_url,
    import_ukrnet_news,
    parse_ukrnet_news_list,
    resolve_original_url,
)
from news.views import (
    RSS_AUTO_REFRESH_INTERVAL_SECONDS,
    RSS_AUTO_REFRESH_LAST_KEY,
    RSS_REFRESH_LOCK_KEY,
    RSS_REFRESH_STATUS_KEY,
    convert_docx_to_pdf,
    process_news_fields,
    run_news_sources_refresh_job,
    run_rss_refresh_job,
    start_news_sources_refresh,
    start_rss_refresh,
    translate_saved_rss_titles,
)
from news.word_export import build_warship_chart_image
from users.models import User


class NewsSubsystemTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="news-author",
            password="SafeTestPassword472!",
            has_special_rights=True,
        )
        self.other_user = User.objects.create_user(
            username="other-author",
            password="SafeTestPassword472!",
            has_special_rights=True,
        )
        self.news_permission = Permission.objects.get(
            codename="can_use_news_journal",
            content_type__app_label="news",
        )
        self.my_cabinet_permission = Permission.objects.get(
            codename="can_use_my_cabinet",
            content_type__app_label="news",
        )
        self.employee_cabinet_permission = Permission.objects.get(
            codename="can_use_employee_cabinet",
            content_type__app_label="news",
        )
        self.user.user_permissions.add(self.news_permission)
        self.other_user.user_permissions.add(self.news_permission)

    def article_data(self, title="Test news"):
        return {
            "title": title,
            "sentence_summary": "One sentence summary.",
            "paragraph_summary": "A short paragraph describing the news.",
            "original_url": "https://example.com/original",
        }

    def test_news_card_lease_blocks_other_user_and_mutations(self):
        article = UserNews.objects.create(**self.article_data(), created_by=self.user, updated_by=self.user)
        self.client.force_login(self.user)
        opened = self.client.get(reverse("news:article_edit", args=[article.pk]))
        self.assertTrue(opened.context["card_edit_token"])
        self.client.force_login(self.other_user)
        response = self.client.get(reverse("news:article_edit", args=[article.pk]))
        self.assertContains(response, "news-author")
        self.assertContains(response, "Редагування заборонено")
        self.assertIsNone(response.context["card_edit_token"])
        self.client.post(reverse("news:article_edit", args=[article.pk]), self.article_data("Forbidden"))
        article.refresh_from_db()
        self.assertEqual(article.title, "Test news")
        for route, data in (("delete_article", {}), ("update_short_output", {"short_output": "short"})):
            denied = self.client.post(reverse(f"news:{route}", args=[article.pk]), data)
            self.assertEqual(denied.status_code, 409)
        self.client.post(reverse("news:bulk_action"), {"selected_articles": [article.pk], "action": "delete"})
        self.assertTrue(UserNews.objects.filter(pk=article.pk).exists())

    def test_news_card_lease_renews_releases_and_expires(self):
        article = UserNews.objects.create(**self.article_data(), created_by=self.user, updated_by=self.user)
        self.client.force_login(self.user)
        opened = self.client.get(reverse("news:article_edit", args=[article.pk]))
        token = opened.context["card_edit_token"]
        lease_url = reverse("news:article_edit_lease", args=[article.pk])
        self.assertEqual(self.client.post(lease_url, {"editing_token": token}).status_code, 200)
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.post(lease_url, {"editing_token": token, "action": "release"}).status_code, 409)
        UserNews.objects.filter(pk=article.pk).update(editing_expires_at=timezone.now() - timedelta(seconds=1))
        opened = self.client.get(reverse("news:article_edit", args=[article.pk]))
        new_token = opened.context["card_edit_token"]
        self.assertTrue(new_token)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(lease_url, {"editing_token": token}).status_code, 409)
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.post(lease_url, {"editing_token": new_token, "action": "release"}).status_code, 200)
        article.refresh_from_db()
        self.assertIsNone(article.editing_user_id)

    def test_news_card_save_releases_lease_and_stale_tab_is_rejected(self):
        article = UserNews.objects.create(**self.article_data(), created_by=self.user, updated_by=self.user)
        self.client.force_login(self.user)
        edit_url = reverse("news:article_edit", args=[article.pk])
        first = self.client.get(edit_url).context["card_edit_token"]
        second = self.client.get(edit_url).context["card_edit_token"]
        self.client.post(edit_url, {**self.article_data("Stale"), "editing_token": first})
        article.refresh_from_db()
        self.assertEqual(article.title, "Test news")
        response = self.client.post(edit_url, {**self.article_data("Saved"), "editing_token": second})
        self.assertEqual(response.status_code, 302)
        article.refresh_from_db()
        self.assertEqual(article.title, "Saved")
        self.assertIsNone(article.editing_user_id)

    def test_regular_user_has_no_access(self):
        regular_user = User.objects.create_user(username="regular")
        self.client.force_login(regular_user)

        response = self.client.get(reverse("news:journal"))

        self.assertEqual(response.status_code, 403)

    def test_feedly_opml_import_creates_sources_without_duplicates(self):
        initial_source_count = RSSSource.objects.count()
        opml_path = Path("tmp_test_feedly.opml")
        opml_path.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
            <opml version="1.0"><body>
              <outline text="Tech">
                <outline text="Example Feed" title="Example Feed" xmlUrl="https://example.com/rss.xml" htmlUrl="https://example.com/"/>
                <outline text="Example Feed Duplicate" xmlUrl="https://example.com/rss.xml" htmlUrl="https://example.com/"/>
                <outline text="Atom Feed" xmlUrl="https://example.com/atom.xml"/>
              </outline>
            </body></opml>""",
            encoding="utf-8",
        )
        try:
            call_command("import_feedly_opml", str(opml_path))
            call_command("import_feedly_opml", str(opml_path))
        finally:
            opml_path.unlink(missing_ok=True)

        self.assertEqual(RSSSource.objects.count(), initial_source_count + 2)
        self.assertTrue(RSSSource.objects.filter(feed_url="https://example.com/rss.xml").exists())
        self.assertTrue(RSSSource.objects.filter(feed_url="https://example.com/atom.xml").exists())

    def test_rss_journal_filters_source_and_keeps_pagination_query(self):
        source = RSSSource.objects.create(
            name="Example RSS",
            feed_url="https://example.com/rss.xml",
            sort_order=1,
            last_scan_new_count=30,
        )
        other_source = RSSSource.objects.create(
            name="Other RSS",
            feed_url="https://example.com/other.xml",
            sort_order=2,
        )
        for index in range(30):
            RSSNewsItem.objects.create(
                source=source,
                item_uid=f"source-news-{index}",
                title=f"News {index}",
                description="Clean text",
                link=f"https://example.com/news/{index}",
                published_at=timezone.now() - timedelta(minutes=index),
            )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"), {"source": source.pk, "period": "6h"})

        self.assertContains(response, 'class="btn rss-journal-button"')
        self.assertContains(response, ".rss-news-panel {\n            order: 1;")
        self.assertContains(response, "Стрічки RSS та Atom із підключених джерел")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RSS-новини")
        self.assertContains(response, "Example RSS")
        self.assertContains(response, "rss-source-new-count")
        self.assertContains(response, ">30</span>")
        self.assertContains(response, "News 0")
        self.assertContains(response, "rss-source-name")
        self.assertContains(response, 'id="rss-refresh-progress"')
        self.assertContains(response, 'id="rss-refresh-progress-text"')
        self.assertContains(response, 'id="rss-auto-refresh-timer"')
        self.assertContains(response, 'id="rss-auto-refresh-countdown"')
        self.assertContains(response, 'id="rss-scan-summary"')
        self.assertContains(response, 'id="rss-scan-item-count"')
        self.assertContains(response, 'id="rss-scan-last-at"')
        self.assertContains(response, 'id="rss-scan-added"')
        self.assertContains(response, 'id="rss-scan-old-deleted"')
        self.assertContains(response, "У базі:")
        self.assertContains(response, "Останнє сканування:")
        self.assertContains(response, "Наступний парсинг через")
        self.assertContains(response, "updateRefreshProgress")
        self.assertContains(response, "updateScanSummary")
        self.assertContains(response, "pollAutoRefreshStatus")
        self.assertContains(response, "restoreRefreshButtonState(refreshButton)")
        self.assertContains(response, 'status.state !== "running"')
        self.assertContains(response, "newsRssRefreshProgress")
        self.assertContains(response, "stableRefreshStatus")
        self.assertContains(response, "storedCurrent > 0 && incomingCurrent === 0")
        self.assertContains(response, "rss-translate-title")
        self.assertContains(response, "rss-item-title")
        self.assertContains(response, 'id="rss-refresh-button"')
        self.assertContains(response, "Сканувати зараз")
        self.assertNotContains(response, 'id="rss-import-ukrnet-button"')
        self.assertNotContains(response, "Завантажити UKR.NET")
        self.assertContains(response, "maybeReloadAfterRefreshBatch")
        self.assertContains(response, reverse("news:rss_item_translate_title", args=[0]))
        self.assertNotContains(response, "rss-translate-titles-button")
        self.assertNotContains(response, "rss-translate-progress")
        self.assertNotContains(response, "page=2")
        self.assertContains(response, "Other RSS")

    def test_rss_journal_displays_rss_item_image_and_original_source_name(self):
        source = RSSSource.objects.get(feed_url="https://www.ukr.net/news/main.html")
        RSSNewsItem.objects.create(
            source=source,
            item_uid="ukrnet-image",
            title="Новина із зображенням",
            description="Опис новини\n\nіз переносами",
            link="https://example.com/news",
            original_source_name="Example Media",
            image_url="https://example.com/photo.jpg",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Example Media")
        self.assertContains(response, 'class="rss-item-image"')
        self.assertContains(response, 'src="https://example.com/photo.jpg"')
        self.assertContains(response, "white-space: normal;")
        self.assertNotContains(response, "white-space: pre-line;")

    @patch("news.views.start_news_sources_refresh")
    def test_rss_journal_refresh_button_starts_background_refresh(self, start_refresh):
        source = RSSSource.objects.create(
            name="Manual RSS",
            feed_url="https://example.com/rss.xml",
        )
        other_source = RSSSource.objects.create(
            name="Other Manual RSS",
            feed_url="https://example.com/other.xml",
        )
        start_refresh.return_value = (
            True,
            {"state": "running", "message": "Ручне сканування новин запущено."},
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"), {"source": source.pk, "refresh": "1"})

        self.assertEqual(response.status_code, 200)
        start_refresh.assert_called_once_with(force=True)
        self.assertContains(response, "Ручне сканування новин запущено")

    @patch("news.views.threading.Thread")
    def test_rss_refresh_start_status_contains_progress_totals(self, thread_class):
        self.addCleanup(cache.delete, RSS_REFRESH_LOCK_KEY)
        first = RSSSource.objects.create(name="First RSS", feed_url="https://example.com/first.xml")
        second = RSSSource.objects.create(name="Second RSS", feed_url="https://example.com/second.xml")
        rss_total = RSSSource.objects.exclude(
            feed_url__in=[UKRNET_FEED_URL, PUBLIKA_FEED_URL],
        ).filter(is_active=True).count()
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_refresh_start"))

        self.assertEqual(response.status_code, 200)
        status = response.json()["status"]
        self.assertEqual(status["current"], 0)
        self.assertEqual(status["total"], rss_total + 1)
        self.assertEqual(status["progress_percent"], 0)
        self.assertEqual(status["remaining"], rss_total + 1)
        self.assertEqual(status["phase"], "start")
        self.assertEqual(status["rss_current"], 0)
        self.assertEqual(status["rss_total"], rss_total)
        thread_class.assert_called_once()

    @patch("news.views.threading.Thread")
    def test_rss_refresh_start_blocks_a_second_job(self, thread_class):
        self.addCleanup(cache.delete, RSS_REFRESH_LOCK_KEY)
        first_started, first_status = start_rss_refresh([1])
        second_started, second_status = start_rss_refresh([2])

        self.assertTrue(first_started)
        self.assertFalse(second_started)
        self.assertEqual(first_status["state"], "running")
        self.assertEqual(second_status["state"], "running")
        self.assertEqual(second_status["message"], first_status["message"])
        self.assertEqual(thread_class.call_count, 1)
        self.assertEqual(thread_class.return_value.start.call_count, 1)

    @patch("news.views.threading.Thread")
    def test_start_news_sources_refresh_sets_auto_timer_status(self, thread_class):
        self.addCleanup(cache.delete, RSS_REFRESH_LOCK_KEY)
        self.addCleanup(cache.delete, RSS_REFRESH_STATUS_KEY)
        self.addCleanup(cache.delete, RSS_AUTO_REFRESH_LAST_KEY)

        started, status = start_news_sources_refresh()

        self.assertTrue(started)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["auto_refresh_interval_seconds"], RSS_AUTO_REFRESH_INTERVAL_SECONDS)
        self.assertIn("last_refresh_at", status)
        self.assertIn("next_refresh_at", status)
        self.assertGreaterEqual(status["seconds_to_next_refresh"], 0)
        thread_class.assert_called_once()
        self.assertEqual(thread_class.return_value.start.call_count, 1)

    @patch("news.views.threading.Thread")
    def test_start_news_sources_refresh_throttles_repeated_login_start(self, thread_class):
        self.addCleanup(cache.delete, RSS_REFRESH_LOCK_KEY)
        self.addCleanup(cache.delete, RSS_REFRESH_STATUS_KEY)
        self.addCleanup(cache.delete, RSS_AUTO_REFRESH_LAST_KEY)

        first_started, first_status = start_news_sources_refresh()
        cache.delete(RSS_REFRESH_LOCK_KEY)
        second_started, second_status = start_news_sources_refresh()

        self.assertTrue(first_started)
        self.assertFalse(second_started)
        self.assertEqual(first_status["state"], "running")
        self.assertEqual(second_status["auto_refresh_interval_seconds"], RSS_AUTO_REFRESH_INTERVAL_SECONDS)
        self.assertGreater(second_status["seconds_to_next_refresh"], 0)
        self.assertEqual(thread_class.call_count, 1)

    def test_rss_refresh_status_returns_auto_timer_fields(self):
        self.addCleanup(cache.delete, RSS_REFRESH_STATUS_KEY)
        self.addCleanup(cache.delete, RSS_AUTO_REFRESH_LAST_KEY)
        started_at = timezone.now()
        next_refresh_at = started_at + timedelta(seconds=RSS_AUTO_REFRESH_INTERVAL_SECONDS)
        cache.set(RSS_AUTO_REFRESH_LAST_KEY, started_at.isoformat(), 300)
        cache.set(
            RSS_REFRESH_STATUS_KEY,
            {
                "state": "done",
                "message": "ok",
                "updated_at": started_at.isoformat(),
                "last_refresh_at": started_at.isoformat(),
                "next_refresh_at": next_refresh_at.isoformat(),
            },
            300,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_refresh_status"))

        self.assertEqual(response.status_code, 200)
        status = response.json()["status"]
        self.assertEqual(status["auto_refresh_interval_seconds"], RSS_AUTO_REFRESH_INTERVAL_SECONDS)
        self.assertIn("next_refresh_at", status)
        self.assertGreater(status["seconds_to_next_refresh"], 0)
        self.assertIn("scan_summary", status)
        self.assertEqual(status["scan_summary"]["item_count"], RSSNewsItem.objects.count())

    @override_settings(NEWS_RSS_SCHEDULER_ENABLED=True)
    def test_news_scheduler_start_conditions(self):
        self.assertFalse(should_start_scheduler(["manage.py", "test"], {}))
        self.assertFalse(should_start_scheduler(["manage.py", "runserver"], {}))
        self.assertTrue(should_start_scheduler(["manage.py", "runserver"], {"RUN_MAIN": "true"}))

    @patch("users.views.start_news_parsing_after_login")
    def test_successful_login_starts_news_parsing(self, start_parsing):
        response = self.client.post(
            reverse("user:login"),
            {"username": self.user.username, "password": "SafeTestPassword472!"},
        )

        self.assertEqual(response.status_code, 302)
        start_parsing.assert_called_once()

    @patch("news.views.fetch_source_items")
    def test_rss_refresh_adds_new_items_without_removing_existing_items(self, fetch_items):
        source = RSSSource.objects.create(
            name="Duplicate RSS",
            feed_url="https://example.com/rss.xml",
        )
        original = RSSNewsItem.objects.create(
            source=source,
            item_uid="original-title",
            title="Тестова новина",
            description="Original",
            link="https://example.com/original",
            published_at=timezone.now(),
        )

        statuses = []

        def create_duplicate(*args, **kwargs):
            self.assertTrue(RSSNewsItem.objects.filter(pk=original.pk).exists())
            threshold_age = timezone.now() - kwargs["min_published_at"]
            self.assertGreaterEqual(threshold_age, timedelta(hours=24))
            self.assertLess(threshold_age, timedelta(hours=24, seconds=5))
            statuses.append(cache.get(RSS_REFRESH_STATUS_KEY))
            RSSNewsItem.objects.create(
                source=source,
                item_uid="new-original-title",
                title="Тестова новина",
                description="New original",
                link="https://example.com/new-original",
                published_at=timezone.now(),
            )
            RSSNewsItem.objects.create(
                source=source,
                item_uid="duplicate-title",
                title="  тестова НОВИНА  ",
                description="Duplicate",
                link="https://example.com/duplicate",
                published_at=timezone.now(),
            )
            return []

        fetch_items.side_effect = create_duplicate

        run_rss_refresh_job([source.pk])

        items = RSSNewsItem.objects.all()
        self.assertEqual(items.count(), 3)
        self.assertTrue(RSSNewsItem.objects.filter(pk=original.pk).exists())
        self.assertTrue(RSSNewsItem.objects.filter(item_uid="new-original-title").exists())
        self.assertTrue(RSSNewsItem.objects.filter(item_uid="duplicate-title").exists())
        self.assertEqual(statuses[0]["state"], "running")
        self.assertEqual(statuses[0]["source_name"], "Duplicate RSS")
        self.assertEqual(statuses[0]["current"], 0)
        self.assertEqual(statuses[0]["total"], 2)
        self.assertEqual(statuses[0]["rss_current"], 0)
        self.assertEqual(statuses[0]["rss_total"], 1)
        self.assertEqual(
            statuses[0]["message"],
            "Читається RSS-стрічка: Duplicate RSS (1 із 1)",
        )
        final_status = cache.get(RSS_REFRESH_STATUS_KEY)
        self.assertEqual(final_status["state"], "done")
        self.assertEqual(final_status["loaded"], 2)
        self.assertEqual(final_status["duplicates_deleted"], 0)
        self.assertEqual(final_status["removed_before_refresh"], 0)
        self.assertEqual(final_status["current"], 2)
        self.assertEqual(final_status["total"], 2)
        self.assertEqual(final_status["remaining"], 0)
        self.assertEqual(final_status["source_counts"], {source.pk: 2})
        source.refresh_from_db()
        self.assertEqual(source.last_scan_new_count, 2)

    @patch("news.views.fetch_source_items", return_value=[])
    def test_news_sources_refresh_deletes_only_old_unselected_items(self, fetch_items):
        source = RSSSource.objects.create(name="Cleanup RSS", feed_url="https://example.com/rss.xml")
        old_unselected = RSSNewsItem.objects.create(
            source=source,
            item_uid="old-unselected",
            title="Old unselected",
            published_at=timezone.now() - timedelta(hours=25),
        )
        old_selected = RSSNewsItem.objects.create(
            source=source,
            item_uid="old-selected",
            title="Old selected",
            published_at=timezone.now() - timedelta(hours=25),
            is_selected=True,
        )
        fresh_unselected = RSSNewsItem.objects.create(
            source=source,
            item_uid="fresh-unselected",
            title="Fresh unselected",
            published_at=timezone.now() - timedelta(hours=23, minutes=59),
        )

        result = run_news_sources_refresh_job(source_ids=[source.pk], include_ukrnet=False)

        self.assertTrue(result["ok"])
        self.assertEqual(result["old_deleted"], 1)
        self.assertFalse(RSSNewsItem.objects.filter(pk=old_unselected.pk).exists())
        self.assertTrue(RSSNewsItem.objects.filter(pk=old_selected.pk).exists())
        self.assertTrue(RSSNewsItem.objects.filter(pk=fresh_unselected.pk).exists())

    @patch("news.views.fetch_source_items", return_value=[])
    def test_rss_refresh_job_releases_lock_after_finish(self, fetch_items):
        source = RSSSource.objects.create(name="Lock RSS", feed_url="https://example.com/rss.xml")
        lock_token = "test-lock-token"
        cache.set(RSS_REFRESH_LOCK_KEY, {"token": lock_token, "type": "rss"}, 300)

        run_rss_refresh_job([source.pk], lock_token=lock_token)

        self.assertIsNone(cache.get(RSS_REFRESH_LOCK_KEY))
        final_status = cache.get(RSS_REFRESH_STATUS_KEY)
        self.assertEqual(final_status["state"], "done")

    @patch("news.views.fetch_source_items", return_value=[])
    def test_rss_refresh_excludes_ukrnet_parser_and_keeps_ukrnet_items(self, fetch_items):
        rss_source = RSSSource.objects.create(name="Regular RSS", feed_url="https://example.com/rss.xml")
        ukrnet_source = RSSSource.objects.get(feed_url="https://www.ukr.net/news/main.html")
        ukrnet_item = RSSNewsItem.objects.create(
            source=ukrnet_source,
            item_uid="keep-ukrnet-item",
            title="UKR.NET item",
            link="https://example.com/ukrnet-item",
            published_at=timezone.now(),
        )

        run_rss_refresh_job([rss_source.pk, ukrnet_source.pk])

        fetch_items.assert_called_once()
        self.assertTrue(RSSNewsItem.objects.filter(pk=ukrnet_item.pk).exists())
        final_status = cache.get(RSS_REFRESH_STATUS_KEY)
        self.assertEqual(final_status["state"], "done")
        self.assertEqual(final_status["current"], 2)
        self.assertEqual(final_status["total"], 2)
        self.assertEqual(final_status["rss_total"], 1)
        self.assertNotIn(str(ukrnet_source.pk), final_status["source_counts"])

    @patch("news.views.fetch_source_items", return_value=[])
    def test_news_sources_refresh_excludes_ukrnet_import(self, fetch_items):
        rss_source = RSSSource.objects.create(name="Regular RSS", feed_url="https://example.com/rss.xml")
        ukrnet_source = RSSSource.objects.get(feed_url="https://www.ukr.net/news/main.html")
        result = run_news_sources_refresh_job(source_ids=[rss_source.pk, ukrnet_source.pk], include_ukrnet=True)

        self.assertTrue(result["ok"])
        fetch_items.assert_called_once()
        self.assertEqual(result["added"], 0)
        self.assertNotIn(ukrnet_source.pk, result["source_counts"])

    @patch("news.views.fetch_source_items", return_value=[])
    def test_full_news_sources_refresh_excludes_ukrnet_and_publika(self, fetch_items):
        RSSSource.objects.create(name="Regular RSS", feed_url="https://example.com/rss.xml")
        ukrnet_source = RSSSource.objects.get(feed_url="https://www.ukr.net/news/main.html")
        publika_source = RSSSource.objects.get(feed_url="https://www.publika.ua/")

        result = run_news_sources_refresh_job(include_ukrnet=True)

        self.assertTrue(result["ok"])
        called_sources = {call.args[0].pk for call in fetch_items.call_args_list}
        expected_sources = set(
            RSSSource.objects.filter(is_active=True).exclude(
                pk__in=[ukrnet_source.pk, publika_source.pk],
            ).values_list("pk", flat=True)
        )
        self.assertEqual(called_sources, expected_sources)
        self.assertEqual(result["added"], 0)
        self.assertNotIn(ukrnet_source.pk, result["source_counts"])
        self.assertNotIn(publika_source.pk, result["source_counts"])

    @patch("news.rss.fetch_source_items", return_value=[])
    def test_collect_rss_items_reports_each_source_progress(self, fetch_items):
        first = RSSSource.objects.create(name="Перша стрічка", feed_url="https://example.com/first.xml")
        second = RSSSource.objects.create(name="Друга стрічка", feed_url="https://example.com/second.xml")
        progress = []

        collect_rss_items(
            [first, second],
            progress_callback=lambda source, current, total: progress.append(
                (source.name, current, total)
            ),
        )

        self.assertEqual(
            progress,
            [("Перша стрічка", 1, 2), ("Друга стрічка", 2, 2)],
        )
        self.assertEqual(fetch_items.call_count, 2)

    def test_rss_delete_duplicates_removes_repeated_title_prefixes(self):
        source = RSSSource.objects.create(
            name="Duplicate RSS",
            feed_url="https://example.com/rss.xml",
        )
        original_title = "А" * 50 + " перша новина"
        duplicate_title = "А" * 50 + " друга новина"
        original = RSSNewsItem.objects.create(
            source=source,
            item_uid="original-title-prefix",
            title=original_title,
            description="Original",
            link="https://example.com/original-prefix",
            published_at=timezone.now(),
        )
        duplicate = RSSNewsItem.objects.create(
            source=source,
            item_uid="duplicate-title-prefix",
            title=duplicate_title,
            description="Duplicate",
            link="https://example.com/duplicate-prefix",
            published_at=timezone.now(),
        )
        unique = RSSNewsItem.objects.create(
            source=source,
            item_uid="unique-title-prefix",
            title="Унікальна новина",
            description="Unique",
            link="https://example.com/unique-prefix",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_delete_duplicate_items"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted"], 1)
        self.assertEqual(response.json()["deleted_ids"], [duplicate.pk])
        self.assertTrue(RSSNewsItem.objects.filter(pk=original.pk).exists())
        self.assertFalse(RSSNewsItem.objects.filter(pk=duplicate.pk).exists())
        self.assertTrue(RSSNewsItem.objects.filter(pk=unique.pk).exists())

    @patch("news.views.translate_rss_title_to_ukrainian")
    def test_rss_translate_titles_updates_only_non_ukrainian_titles(self, translate_title):
        source = RSSSource.objects.create(
            name="Translate RSS",
            feed_url="https://example.com/rss.xml",
        )
        english_item = RSSNewsItem.objects.create(
            source=source,
            item_uid="english-title",
            title="Breaking news from Europe",
            description="Description must stay unchanged",
            link="https://example.com/english",
            published_at=timezone.now(),
        )
        ukrainian_item = RSSNewsItem.objects.create(
            source=source,
            item_uid="ukrainian-title",
            title="Україна посилила захист",
            description="Український опис",
            link="https://example.com/ukrainian",
            published_at=timezone.now(),
        )
        hidden_item = RSSNewsItem.objects.create(
            source=source,
            item_uid="hidden-title",
            title="Hidden English title",
            description="Hidden",
            link="https://example.com/hidden",
            published_at=timezone.now(),
        )
        translate_title.return_value = "Термінові новини з Європи"
        self.client.force_login(self.user)

        result = translate_saved_rss_titles(
            item_ids=[english_item.pk, ukrainian_item.pk],
            batch_size=2,
        )

        self.assertEqual(result["translated"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["errors"], 0)
        translate_title.assert_called_once_with("Breaking news from Europe")
        english_item.refresh_from_db()
        ukrainian_item.refresh_from_db()
        hidden_item.refresh_from_db()
        self.assertEqual(english_item.title, "Термінові новини з Європи")
        self.assertEqual(english_item.description, "Description must stay unchanged")
        self.assertEqual(english_item.link, "https://example.com/english")
        self.assertEqual(ukrainian_item.title, "Україна посилила захист")
        self.assertEqual(hidden_item.title, "Hidden English title")

    @patch("news.views.start_rss_translate")
    def test_rss_translate_titles_endpoint_starts_progress_job_for_selected_page_items(self, start_translate):
        start_translate.return_value = (
            True,
            {
                "state": "running",
                "message": "Переклад заголовків запущено.",
                "total": 2,
                "processed": 0,
                "translated": 0,
                "skipped": 0,
                "errors": 0,
            },
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_translate_titles"), {"rss_item_ids": ["10", "11"]})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(response.json()["started"])
        start_translate.assert_called_once_with([10, 11])

    @patch("news.views.translate_rss_title_to_ukrainian")
    def test_rss_item_translate_title_endpoint_updates_one_title(self, translate_title):
        source = RSSSource.objects.create(
            name="Single Translate RSS",
            feed_url="https://example.com/rss.xml",
        )
        item = RSSNewsItem.objects.create(
            source=source,
            item_uid="single-english-title",
            title="Breaking news from Europe",
            description="Description must stay unchanged",
            link="https://example.com/english",
            published_at=timezone.now(),
        )
        translate_title.return_value = "Термінові новини з Європи"
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_item_translate_title", args=[item.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(response.json()["translated"])
        self.assertEqual(response.json()["title"], "Термінові новини з Європи")
        translate_title.assert_called_once_with("Breaking news from Europe")
        item.refresh_from_db()
        self.assertEqual(item.title, "Термінові новини з Європи")
        self.assertEqual(item.description, "Description must stay unchanged")
        self.assertIn("термінові новини з європи", item.search_text)

    def test_rss_fetch_uses_cache(self):
        cache.clear()
        source = RSSSource.objects.create(name="Cached RSS", feed_url="https://example.com/rss.xml")
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><item>
            <title>Cached title</title>
            <description><![CDATA[<strong>Cached</strong> description]]></description>
            <link>https://example.com/cached</link>
            <pubDate>{timezone.now().isoformat()}</pubDate>
        </item></channel></rss>""".encode("utf-8")

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self, _limit):
                return xml

        with patch(
            "socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            ],
        ), patch("urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            first = fetch_source_items(source)
            second = fetch_source_items(source)

        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(first[0].title, "Cached title")
        self.assertEqual(second[0].description, "Cached description")
        self.assertTrue(RSSNewsItem.objects.filter(title="Cached title").exists())

    def test_rss_journal_keyword_search_uses_database_before_pagination(self):
        source = RSSSource.objects.create(name="Keyword RSS", feed_url="https://example.com/rss.xml")
        for index in range(130):
            RSSNewsItem.objects.create(
                source=source,
                item_uid=f"keyword-{index}",
                title="Звичайна новина",
                description="Без ключових слів",
                link=f"https://example.com/ordinary/{index}",
                published_at=timezone.now() - timedelta(minutes=index % 60),
            )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="keyword-match",
            title="Новина про Путін",
            description="Знайдена через ORM",
            link="https://example.com/match",
            published_at=timezone.now() - timedelta(minutes=5),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"), {"keywords": "путін"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Новина про Путін")
        self.assertContains(response, "Знайдено: 1")

    def test_rss_keyword_filter_keeps_selected_without_match(self):
        source = RSSSource.objects.create(name="Selected RSS", feed_url="https://example.com/rss.xml")
        RSSNewsItem.objects.create(
            source=source,
            item_uid="selected-no-keyword",
            title="Без ключового слова",
            description="Звичайний опис",
            link="https://example.com/selected",
            published_at=timezone.now(),
            is_selected=True,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"), {"keywords": "путін"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Без ключового слова")

    def test_parse_publika_news_list_reads_title_description_link_time_and_image(self):
        html = """
        <div class="ag-container-news">
            <a class="ag-name-news" href="/rssnews/uanews/1/">
                <span title="Середа, 16 вересня 2026 г. , 15:43">15:43</span>
            </a>
            <a class="ag-title-news news-view" href="#desk1-1" id="1">
                Короткий заголовок новини
            </a>
            <a class="ag-name-news" href="/rssnews/3">УНІАН</a>
            <div class="collapse" id="desk1-1">
                <a href="https://example.com/news/1" class="news-view-link">
                    <span class="rssnews-description">
                        Короткий опис новини з лєнти сайту.
                    </span>
                </a>
                <div class="ag-image" style="background-image:url(https://example.com/photo.jpg)"></div>
            </div>
        </div>
        """

        items = parse_publika_news_list(html)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Короткий заголовок новини")
        self.assertEqual(items[0].description, "Короткий опис новини з лєнти сайту.")
        self.assertEqual(items[0].original_url, "https://example.com/news/1")
        self.assertEqual(items[0].image_url, "https://example.com/photo.jpg")
        self.assertEqual(timezone.localtime(items[0].published_at).strftime("%Y-%m-%d %H:%M"), "2026-09-16 15:43")

    @patch("news.publika.fetch_publika_html")
    def test_import_publika_news_creates_rss_items_with_publika_source(self, fetch_html):
        fetch_html.return_value = """
        <div class="ag-container-news">
            <a class="ag-name-news" href="/rssnews/uanews/1/">
                <span title="Середа, 16 вересня 2026 г. , 15:43">15:43</span>
            </a>
            <a class="ag-title-news news-view" href="#desk1-1" id="1">
                Новина Publika
            </a>
            <a class="ag-name-news" href="/rssnews/3">УНІАН</a>
            <div class="collapse" id="desk1-1">
                <a href="https://example.com/news/1" class="news-view-link">
                    <span class="rssnews-description">Опис новини Publika.</span>
                </a>
                <div class="ag-image" style="background-image:url(https://example.com/photo.jpg)"></div>
            </div>
        </div>
        """

        first_result = import_publika_news(limit=10)
        second_result = import_publika_news(limit=10)

        source = RSSSource.objects.get(feed_url="https://www.publika.ua/")
        item = RSSNewsItem.objects.get(source=source)
        self.assertTrue(first_result["ok"])
        self.assertEqual(first_result["added"], 1)
        self.assertEqual(second_result["added"], 0)
        self.assertEqual(second_result["duplicates"], 1)
        self.assertEqual(source.name, "publika.ua")
        self.assertEqual(item.title, "Новина Publika")
        self.assertEqual(item.description, "Опис новини Publika.")
        self.assertEqual(item.link, "https://example.com/news/1")
        self.assertEqual(item.image_url, "https://example.com/photo.jpg")
        self.assertEqual(item.source_name, "publika.ua")
        self.assertEqual(item.original_source_name, "")

    def test_parse_ukrnet_news_list_reads_title_source_link_and_time(self):
        html = """
        <section class="im">
            <time class="im-tm">09:15</time>
            <a class="im-tl_a" href="https://example.com/news/1">Перша новина</a>
            <a class="im-pr_a" href="/source/example">(Example Media)</a>
        </section>
        <section class="im">
            <time class="im-tm">09:20</time>
            <a class="im-tl_a" href="/cluster/main/test">Друга новина</a>
            <a class="im-pr_a">Second Media</a>
        </section>
        """

        items = parse_ukrnet_news_list(html)

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, "Перша новина")
        self.assertEqual(items[0].original_url, "https://example.com/news/1")
        self.assertEqual(items[0].original_source_name, "Example Media")
        self.assertEqual(items[1].original_url, "https://www.ukr.net/cluster/main/test")

    def test_ukrnet_cluster_uses_first_external_news_url(self):
        html = """
        <html><body>
            <a class="im-pr_a" href="https://source.example.com/">Назва джерела</a>
            <a class="im-tl_a" href="https://first.example.com/news/1">Перший ресурс</a>
            <a class="im-tl_a" href="https://second.example.com/news/2">Другий ресурс</a>
            <script>{"link_original":"https://fallback.example.com/news/3"}</script>
        </body></html>
        """

        original_url = extract_ukrnet_cluster_original_url(
            html,
            base_url="https://www.ukr.net/cluster/main/test",
        )

        self.assertEqual(original_url, "https://first.example.com/news/1")

    def test_ukrnet_cluster_extracts_all_external_news_items(self):
        html = """
        <html><body>
            <a class="im-pr_a" href="https://source.example.com/">Назва джерела</a>
            <a class="im-tl_a" href="https://first.example.com/news/1">Перший ресурс</a>
            <a class="im-tl_a" href="https://second.example.com/news/2">Другий ресурс</a>
            <a class="im-tl_a" href="https://third.example.com/news/3">Третій ресурс</a>
            <a class="im-tl_a" href="https://first.example.com/news/1">Дублікат ресурсу</a>
            <a class="im-pr_a" href="https://another-source.example.com/">Інше джерело</a>
            <a class="im-tl_a" href="/news/internal">Внутрішнє посилання</a>
        </body></html>
        """

        items = extract_ukrnet_cluster_items(
            html,
            base_url="https://www.ukr.net/cluster/main/test",
        )

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, "Перший ресурс")
        self.assertEqual(items[0].original_url, "https://first.example.com/news/1")
        self.assertEqual(items[0].original_source_name, "Назва джерела")
        self.assertEqual(items[1].title, "Другий ресурс")
        self.assertEqual(items[1].original_url, "https://second.example.com/news/2")
        self.assertEqual(items[1].original_source_name, "Назва джерела")
        self.assertFalse(any(item.original_url == "https://third.example.com/news/3" for item in items))

    def test_ukrnet_cluster_falls_back_to_link_original(self):
        html = """
        <html><body>
            <a class="im-pr_a" href="https://source.example.com/">Назва джерела</a>
            <script>{"link_original":"https://fallback.example.com/news/3"}</script>
        </body></html>
        """

        original_url = extract_ukrnet_cluster_original_url(
            html,
            base_url="https://www.ukr.net/cluster/main/test",
        )

        self.assertEqual(original_url, "https://fallback.example.com/news/3")

    @patch("news.ukrnet.fetch_article_page")
    def test_resolve_original_url_returns_first_cluster_resource(self, fetch_page):
        fetch_page.return_value = (
            "https://www.ukr.net/cluster/main/test",
            "text/html; charset=utf-8",
            """
            <html><body>
                <a class="im-tl_a" href="https://first.example.com/news/1">Перший ресурс</a>
                <a class="im-tl_a" href="https://second.example.com/news/2">Другий ресурс</a>
            </body></html>
            """,
        )

        original_url = resolve_original_url("https://www.ukr.net/cluster/main/test")

        self.assertEqual(original_url, "https://first.example.com/news/1")
        fetch_page.assert_called_once_with("https://www.ukr.net/cluster/main/test", max_size=1500000)

    @patch("news.ukrnet.fetch_article_details")
    @patch("news.ukrnet.fetch_article_page")
    @patch("news.ukrnet.fetch_ukrnet_html")
    def test_import_ukrnet_news_keeps_all_items_original_source_images_and_duplicates(self, fetch_html, fetch_page, fetch_details):
        fetch_html.return_value = """
        <section class="im">
            <time class="im-tm">09:15</time>
            <a class="im-tl_a" href="https://example.com/news/1">Новина без слова</a>
            <a class="im-pr_a">Example Media</a>
        </section>
        <section class="im">
            <time class="im-tm">09:20</time>
            <a class="im-tl_a" href="/cluster/main/test">Інша новина</a>
            <a class="im-pr_a">Second Media</a>
        </section>
        <section class="im">
            <time class="im-tm">09:25</time>
            <a class="im-tl_a" href="https://example.com/news/3">Дублікат</a>
            <a class="im-pr_a">Third Media</a>
        </section>
        """
        source = RSSSource.objects.get(feed_url="https://www.ukr.net/news/main.html")
        source.name = "Existing"
        source.save(update_fields=("name", "updated_at"))
        RSSNewsItem.objects.create(
            source=source,
            item_uid="existing-ukrnet",
            title="Existing",
            link="https://example.com/news/3",
            published_at=timezone.now(),
        )
        fetch_page.return_value = (
            "https://www.ukr.net/cluster/main/test",
            "text/html; charset=utf-8",
            """
            <html><body>
                <a class="im-pr_a" href="https://source.example.com/">Second Media</a>
                <a class="im-tl_a" href="https://first-resource.example.com/news/2">Перший ресурс</a>
                <a class="im-tl_a" href="https://second-resource.example.com/news/2">Другий ресурс</a>
                <a class="im-tl_a" href="https://third-resource.example.com/news/2">Третій ресурс</a>
            </body></html>
            """,
        )
        fetch_details.side_effect = [
            {
                "title": "",
                "text": "У повному тексті є ключове слово Путін і ще багато змісту.",
                "image_url": "https://example.com/photo1.jpg",
                "published_at": "",
            },
            {
                "title": "",
                "text": "Цей повний текст не містить потрібного слова.",
                "image_url": "https://example.com/photo2.jpg",
                "published_at": "",
            },
            {
                "title": "",
                "text": "Ще один текст окремої статті з кластера UKR.NET.",
                "image_url": "https://example.com/photo3.jpg",
                "published_at": "",
            },
        ]

        result = import_ukrnet_news(keywords_value="путін", limit=10)

        self.assertTrue(result["ok"])
        self.assertEqual(result["fetched"], 4)
        self.assertEqual(result["added"], 3)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["filtered"], 0)
        source.refresh_from_db()
        self.assertEqual(source.name, "UKR.NET")
        self.assertEqual(source.last_scan_new_count, 3)
        item = RSSNewsItem.objects.get(link="https://example.com/news/1")
        self.assertEqual(item.source, source)
        self.assertEqual(item.source_name, "Example Media")
        self.assertEqual(item.image_url, "https://example.com/photo1.jpg")
        self.assertIn("путін", item.search_text)
        self.assertFalse(RSSNewsItem.objects.filter(link="https://www.ukr.net/cluster/main/test").exists())
        first_cluster_item = RSSNewsItem.objects.get(link="https://first-resource.example.com/news/2")
        second_cluster_item = RSSNewsItem.objects.get(link="https://second-resource.example.com/news/2")
        self.assertEqual(first_cluster_item.title, "Перший ресурс")
        self.assertEqual(second_cluster_item.title, "Другий ресурс")
        self.assertEqual(first_cluster_item.source_name, "Second Media")
        self.assertEqual(second_cluster_item.source_name, "Second Media")
        self.assertFalse(RSSNewsItem.objects.filter(link="https://third-resource.example.com/news/2").exists())

    def test_rss_journal_uses_default_keyword_set(self):
        source = RSSSource.objects.create(name="Default Keywords RSS", feed_url="https://example.com/rss.xml")
        RSSKeywordSet.objects.create(name="Other", keywords="інше")
        keyword_set = RSSKeywordSet.objects.create(name="Основний", keywords="унікальне", is_default=True)
        RSSNewsItem.objects.create(
            source=source,
            item_uid="default-keyword-match",
            title="Новина",
            description="Тут є унікальне слово",
            published_at=timezone.now(),
        )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="default-keyword-miss",
            title="Інша новина",
            description="Без збігу",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="унікальне"')
        self.assertContains(response, f'value="{keyword_set.pk}"')

    def test_rss_keyword_set_create_update_delete(self):
        self.client.force_login(self.user)

        create_response = self.client.post(
            reverse("news:rss_keyword_set_create"),
            {"name": "Новий", "keywords": "перше, друге", "is_default": "1"},
        )

        self.assertEqual(create_response.status_code, 200)
        keyword_set = RSSKeywordSet.objects.get(name="Новий")
        self.assertTrue(keyword_set.is_default)
        self.assertEqual(keyword_set.created_by, self.user)

        update_response = self.client.post(
            reverse("news:rss_keyword_set_update", args=[keyword_set.pk]),
            {"name": "Оновлений", "keywords": "третє"},
        )

        self.assertEqual(update_response.status_code, 200)
        keyword_set.refresh_from_db()
        self.assertEqual(keyword_set.name, "Оновлений")
        self.assertEqual(keyword_set.keywords, "третє")
        self.assertFalse(keyword_set.is_default)

        delete_response = self.client.post(reverse("news:rss_keyword_set_delete", args=[keyword_set.pk]))

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(RSSKeywordSet.objects.filter(pk=keyword_set.pk).exists())

    def test_rss_item_select_endpoint_updates_checkbox_state(self):
        source = RSSSource.objects.create(name="Selectable RSS", feed_url="https://example.com/rss.xml")
        item = RSSNewsItem.objects.create(
            source=source,
            item_uid="selectable",
            title="Selectable",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_item_select", args=[item.pk]), {"is_selected": "1"})

        self.assertEqual(response.status_code, 200)
        item.refresh_from_db()
        self.assertTrue(item.is_selected)

    def test_rss_transfer_selected_creates_news_with_only_original_url(self):
        source = RSSSource.objects.create(name="Transfer RSS", feed_url="https://example.com/rss.xml")
        first = RSSNewsItem.objects.create(
            source=source,
            item_uid="transfer-1",
            title="RSS title 1",
            description="RSS description 1",
            link="https://example.com/news/1",
            published_at=timezone.now(),
            is_selected=True,
        )
        second = RSSNewsItem.objects.create(
            source=source,
            item_uid="transfer-2",
            title="RSS title 2",
            description="RSS description 2",
            link="https://example.com/news/2",
            published_at=timezone.now(),
            is_selected=True,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:rss_transfer_selected"),
            {"rss_item_ids": [first.pk, second.pk]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["created"], 2)
        articles = UserNews.objects.order_by("original_url")
        self.assertEqual([article.original_url for article in articles], ["https://example.com/news/1", "https://example.com/news/2"])
        self.assertEqual(articles[0].title, "")
        self.assertEqual(articles[0].sentence_summary, "")
        self.assertEqual(articles[0].paragraph_summary, "")
        self.assertEqual(articles[0].created_by, self.user)
        self.assertEqual(articles[0].updated_by, self.user)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_selected)
        self.assertFalse(second.is_selected)

    def test_rss_transfer_selected_skips_existing_urls_and_empty_selection(self):
        source = RSSSource.objects.create(name="Transfer RSS", feed_url="https://example.com/rss.xml")
        item = RSSNewsItem.objects.create(
            source=source,
            item_uid="transfer-existing",
            title="RSS title",
            link="https://example.com/existing",
            published_at=timezone.now(),
        )
        UserNews.objects.create(
            original_url="https://example.com/existing",
            title="",
            sentence_summary="",
            paragraph_summary="",
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        empty_response = self.client.post(reverse("news:rss_transfer_selected"), {})
        duplicate_response = self.client.post(reverse("news:rss_transfer_selected"), {"rss_item_ids": [item.pk]})

        self.assertEqual(empty_response.status_code, 400)
        self.assertEqual(empty_response.json()["error"], "Виберіть новини.")
        self.assertEqual(duplicate_response.status_code, 200)
        self.assertEqual(duplicate_response.json()["created"], 0)
        self.assertEqual(duplicate_response.json()["existed"], 1)
        self.assertEqual(UserNews.objects.filter(original_url="https://example.com/existing").count(), 1)

    def test_rss_journal_sort_selected_first_and_applies_period_filter(self):
        source = RSSSource.objects.create(name="Sorted RSS", feed_url="https://example.com/rss.xml")
        RSSNewsItem.objects.create(
            source=source,
            item_uid="unselected-newer",
            title="Unselected newer",
            published_at=timezone.now() - timedelta(minutes=1),
        )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="selected-older",
            title="Selected older",
            published_at=timezone.now() - timedelta(minutes=10),
            is_selected=True,
        )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="too-old",
            title="Too old",
            published_at=timezone.now() - timedelta(hours=25),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_journal"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Selected older")
        self.assertContains(response, "Unselected newer")
        self.assertContains(response, "Too old")
        self.assertLess(
            response.content.decode("utf-8").find("Selected older"),
            response.content.decode("utf-8").find("Unselected newer"),
        )

        period_response = self.client.get(reverse("news:rss_journal"), {"period": "24h"})
        self.assertNotContains(period_response, "Too old")

    def test_rss_clear_items_deletes_unselected_database_items_only(self):
        source = RSSSource.objects.create(name="Clear RSS", feed_url="https://example.com/rss.xml")
        source.last_scan_new_count = 2
        source.save(update_fields=("last_scan_new_count", "updated_at"))
        RSSNewsItem.objects.create(
            source=source,
            item_uid="clear-item",
            title="Clear me",
            published_at=timezone.now(),
        )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="keep-item",
            title="Keep me",
            published_at=timezone.now(),
            is_selected=True,
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_clear_items"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted"], 1)
        self.assertEqual(response.json()["source_counts"][str(source.pk)], 1)
        self.assertEqual(list(RSSNewsItem.objects.values_list("title", flat=True)), ["Keep me"])
        source.refresh_from_db()
        # Clearing the journal preserves the historical last-scan result.
        self.assertEqual(source.last_scan_new_count, 2)

    def test_rss_undo_restores_last_selection_change(self):
        source = RSSSource.objects.create(name="Undo RSS", feed_url="https://example.com/rss.xml")
        item = RSSNewsItem.objects.create(
            source=source,
            item_uid="undo-selection",
            title="Undo selection",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        self.client.post(reverse("news:rss_item_select", args=[item.pk]), {"is_selected": "1"})
        response = self.client.post(reverse("news:rss_undo"))

        self.assertEqual(response.status_code, 200)
        item.refresh_from_db()
        self.assertFalse(item.is_selected)

    def test_rss_undo_restores_cleared_items(self):
        source = RSSSource.objects.create(name="Undo Clear RSS", feed_url="https://example.com/rss.xml")
        RSSNewsItem.objects.create(
            source=source,
            item_uid="undo-clear",
            title="Undo clear",
            description="Restore me",
            link="https://example.com/undo-clear",
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        self.client.post(reverse("news:rss_clear_items"))
        response = self.client.post(reverse("news:rss_undo"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(RSSNewsItem.objects.filter(title="Undo clear").exists())

    @patch("news.views.validate_feed_source", return_value=("Detected Feed", "https://example.com/"))
    def test_rss_source_create_validates_and_returns_json(self, validate_feed):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:rss_source_create"),
            {"feed_url": "https://example.com/rss.xml", "name": "", "site_url": ""},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["source"]["name"], "Detected Feed")
        self.assertTrue(RSSSource.objects.filter(feed_url="https://example.com/rss.xml").exists())
        validate_feed.assert_called_once_with("https://example.com/rss.xml")

    @patch("news.views.validate_public_feed_url", return_value="https://example.com/rss.xml")
    def test_rss_opml_import_endpoint_counts_duplicates(self, validate_url):
        initial_source_count = RSSSource.objects.count()
        RSSSource.objects.create(name="Existing", feed_url="https://example.com/existing.xml")
        upload = SimpleUploadedFile(
            "feeds.opml",
            b"""<?xml version="1.0" encoding="UTF-8"?>
            <opml version="1.0"><body>
              <outline text="Example Feed" title="Example Feed" xmlUrl="https://example.com/rss.xml" htmlUrl="https://example.com/"/>
              <outline text="Duplicate In File" xmlUrl="https://example.com/rss.xml"/>
              <outline text="Existing" xmlUrl="https://example.com/existing.xml"/>
            </body></opml>""",
            content_type="text/xml",
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rss_opml_import"), {"opml_file": upload})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["added"], 1)
        self.assertEqual(payload["skipped"], 2)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(RSSSource.objects.count(), initial_source_count + 2)
        validate_url.assert_called_once_with("https://example.com/rss.xml")

    def test_rss_opml_export_contains_saved_sources(self):
        RSSSource.objects.create(
            name="Export Feed",
            feed_url="https://example.com/rss.xml",
            site_url="https://example.com/",
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:rss_opml_export"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("rss-feeds-", response["Content-Disposition"])
        content = response.content.decode("utf-8")
        self.assertIn('xmlUrl="https://example.com/rss.xml"', content)
        self.assertIn('htmlUrl="https://example.com/"', content)

    def test_validate_public_feed_url_rejects_private_addresses(self):
        with patch(
            "socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80)),
            ],
        ):
            with self.assertRaises(ValueError):
                validate_public_feed_url("http://localhost/rss.xml")

    def test_special_rights_without_news_user_checkbox_has_no_news_access(self):
        regular_user = User.objects.create_user(
            username="document-user",
            has_special_rights=True,
        )
        self.client.force_login(regular_user)

        response = self.client.get(reverse("news:journal"))

        self.assertEqual(response.status_code, 403)

    def test_news_user_checkbox_allows_news_access_without_special_rights(self):
        news_user = User.objects.create_user(username="news-user-only")
        news_user.user_permissions.add(self.news_permission)
        self.client.force_login(news_user)

        response = self.client.get(reverse("news:journal"))

        self.assertEqual(response.status_code, 200)

    def test_news_group_permission_allows_news_access(self):
        news_user = User.objects.create_user(username="news-group-user")
        group = Group.objects.create(name="News users")
        group.permissions.add(self.news_permission)
        news_user.groups.add(group)
        self.client.force_login(news_user)

        response = self.client.get(reverse("news:journal"))

        self.assertEqual(response.status_code, 200)

    @skipUnless(apps.is_installed("order"), "Employee cabinet is not installed in new_liz")
    def test_my_cabinet_checkbox_controls_my_cabinet_access(self):
        cabinet_user = User.objects.create_user(username="my-cabinet-user")
        self.client.force_login(cabinet_user)

        denied_response = self.client.get(reverse("order:orderss"))
        self.assertRedirects(denied_response, reverse("order:orders2"))

        fallback_response = self.client.get(reverse("order:orders2"))
        self.assertEqual(fallback_response.status_code, 200)

        cabinet_user.user_permissions.add(self.my_cabinet_permission)
        allowed_response = self.client.get(reverse("order:orderss"))
        self.assertEqual(allowed_response.status_code, 200)

    @skipUnless(apps.is_installed("order"), "Employee cabinet is not installed in new_liz")
    def test_my_cabinet_fallback_still_requires_login(self):
        response = self.client.get(reverse("order:orders2"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("order:orders2"), response["Location"])

    @skipUnless(apps.is_installed("order"), "Employee cabinet is not installed in new_liz")
    def test_employee_cabinet_checkbox_controls_employee_cabinet_access(self):
        employee_user = User.objects.create_user(username="employee-cabinet-user")
        self.client.force_login(employee_user)

        denied_response = self.client.get(reverse("order:orders"))
        self.assertEqual(denied_response.status_code, 403)

        employee_user.user_permissions.add(self.employee_cabinet_permission)
        allowed_response = self.client.get(reverse("order:orders"))
        self.assertEqual(allowed_response.status_code, 200)

    def test_non_superuser_admin_cannot_change_subsystem_checkboxes(self):
        from news.admin import UserSubsystemAdminForm

        staff_user = User.objects.create_user(username="staff-admin", is_staff=True)
        form = UserSubsystemAdminForm(
            instance=self.user,
            request=SimpleNamespace(user=staff_user),
        )

        self.assertTrue(form.fields["is_news_user"].disabled)
        self.assertTrue(form.fields["is_my_cabinet_user"].disabled)
        self.assertTrue(form.fields["is_employee_cabinet_user"].disabled)
        self.assertTrue(form.fields["is_accounting_user"].disabled)

    def test_create_records_author_and_editor(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:article_create"),
            self.article_data(),
        )

        article = UserNews.objects.get()
        self.assertRedirects(response, reverse("news:journal"))
        self.assertEqual(article.created_by, self.user)
        self.assertEqual(article.updated_by, self.user)

    def test_journal_shows_news_from_all_users(self):
        UserNews.objects.create(
            **self.article_data("Mine"),
            created_by=self.user,
            updated_by=self.user,
        )
        UserNews.objects.create(
            **self.article_data("Someone else's"),
            created_by=self.other_user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        self.assertContains(response, "Mine")
        self.assertContains(response, "Someone else&#x27;s")

    def test_journal_can_mark_news_for_wide_output(self):
        article = UserNews.objects.create(
            **self.article_data("Wide output news"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        journal_response = self.client.get(reverse("news:journal"))

        self.assertContains(journal_response, "Коротке / широке")
        self.assertContains(journal_response, "news-output-cycle")
        self.assertContains(journal_response, 'data-current-value="exclude"')
        self.assertContains(journal_response, 'data-current-value="wide_1"')
        self.assertNotContains(journal_response, "news-wide-output-select")
        self.assertContains(journal_response, reverse("news:update_wide_output", args=[article.pk]))
        self.assertContains(journal_response, "включити в широке 1")
        self.assertContains(journal_response, "включити в широке 2")
        self.assertContains(journal_response, "це висновок")

        update_response = self.client.post(
            reverse("news:update_wide_output", args=[article.pk]),
            {"wide_output": UserNews.WIDE_OUTPUT_2},
        )

        article.refresh_from_db()
        self.assertEqual(update_response.status_code, 200)
        self.assertTrue(update_response.json()["ok"])
        self.assertEqual(article.wide_output, UserNews.WIDE_OUTPUT_2)
        self.assertEqual(article.updated_by, self.user)

    def test_journal_can_sort_by_wide_output_from_header(self):
        unmarked_article = UserNews.objects.create(
            **self.article_data("Unmarked wide sort news"),
            sort_order=1,
            created_by=self.user,
            updated_by=self.user,
        )
        wide_article = UserNews.objects.create(
            **{
                **self.article_data("Marked wide sort news"),
                "wide_output": UserNews.WIDE_OUTPUT_1,
                "sort_order": 2,
            },
            created_by=self.user,
            updated_by=self.user,
        )
        wide_2_article = UserNews.objects.create(
            **{
                **self.article_data("Wide 2 sort news"),
                "wide_output": UserNews.WIDE_OUTPUT_2,
                "sort_order": 3,
            },
            created_by=self.user,
            updated_by=self.user,
        )
        conclusion_article = UserNews.objects.create(
            **{
                **self.article_data("Conclusion wide sort news"),
                "wide_output": UserNews.WIDE_OUTPUT_CONCLUSION,
                "sort_order": 4,
            },
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"), {"sort": "wide"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Сортувати за позначкою Коротке / широке")
        self.assertContains(response, "Коротке / широке ↓")
        html = response.content.decode("utf-8")
        ordered_titles = [
            wide_article.title,
            wide_2_article.title,
            conclusion_article.title,
            unmarked_article.title,
        ]
        ordered_positions = [html.index(title) for title in ordered_titles]
        self.assertEqual(ordered_positions, sorted(ordered_positions))

    def test_journal_can_mark_news_for_short_output(self):
        article = UserNews.objects.create(
            **self.article_data("Short output news"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        journal_response = self.client.get(reverse("news:journal"))

        self.assertContains(journal_response, "Коротке")
        self.assertContains(journal_response, "news-output-cycle")
        self.assertNotContains(journal_response, "news-short-output-select")
        self.assertContains(journal_response, reverse("news:update_short_output", args=[article.pk]))
        self.assertContains(journal_response, "включити в коротке")

        update_response = self.client.post(
            reverse("news:update_short_output", args=[article.pk]),
            {"short_output": UserNews.SHORT_OUTPUT_INCLUDE},
        )

        article.refresh_from_db()
        self.assertEqual(update_response.status_code, 200)
        self.assertTrue(update_response.json()["ok"])
        self.assertEqual(article.short_output, UserNews.SHORT_OUTPUT_INCLUDE)
        self.assertEqual(article.updated_by, self.user)

    @patch("news.views.rate_news_importance")
    def test_journal_can_rate_news_importance(self, rate_mock):
        rate_mock.return_value = 8
        article = UserNews.objects.create(
            **self.article_data("Important news"),
            created_by=self.user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        journal_response = self.client.get(reverse("news:journal"))

        self.assertContains(journal_response, "Рейтинг")
        self.assertContains(journal_response, "—")
        self.assertContains(journal_response, "Оцінити всі")
        self.assertContains(journal_response, 'id="news-rate-visible-button"')
        self.assertNotContains(journal_response, "news-rate-button")
        self.assertContains(journal_response, reverse("news:rate_article", args=[article.pk]))

        response = self.client.post(reverse("news:rate_article", args=[article.pk]))

        article.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "rating": 8, "label": "8/10"})
        self.assertEqual(article.rating, 8)
        self.assertEqual(article.updated_by, self.user)
        rate_mock.assert_called_once_with(
            article.title,
            f"{article.sentence_summary}\n\n{article.paragraph_summary}",
            article.created_at,
        )

    @patch("news.views.find_duplicate_news")
    def test_journal_compares_pasted_news_with_visible_filtered_articles(self, compare_mock):
        visible = UserNews.objects.create(
            **self.article_data("Visible event"),
            created_by=self.user,
            updated_by=self.user,
        )
        hidden = UserNews.objects.create(
            **self.article_data("Different event"),
            created_by=self.user,
            updated_by=self.user,
        )
        compare_mock.return_value = [
            {
                "article_id": visible.pk,
                "pasted_fragment": "Той самий опис події",
                "explanation": "Збігаються подія, учасники та місце.",
            }
        ]
        self.client.force_login(self.user)

        journal_response = self.client.get(reverse("news:journal"))
        response = self.client.post(
            reverse("news:compare_visible_news"),
            {
                "comparison_text": "Той самий опис події",
                "article_ids": [visible.pk, hidden.pk],
                "q": "Visible",
                "created_date": "",
            },
        )

        self.assertContains(journal_response, 'id="news-duplicate-comparison-text"')
        self.assertContains(journal_response, 'id="news-duplicate-comparison-button"')
        self.assertContains(journal_response, 'id="news-duplicate-comparison-summary"')
        self.assertContains(journal_response, "Знайдено повторів:")
        self.assertNotContains(journal_response, 'id="news-duplicate-result-modal"')
        self.assertContains(journal_response, reverse("news:compare_visible_news"))
        journal_html = journal_response.content.decode()
        self.assertLess(
            journal_html.index('data-resizable-columns'),
            journal_html.index('id="news-journal-search"'),
        )
        self.assertLess(
            journal_html.index('id="news-journal-search"'),
            journal_html.index('id="news-duplicate-comparison-text"'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "ok": True,
                "duplicates": [
                    {
                        "article_id": visible.pk,
                        "short_description": visible.sentence_summary,
                        "pasted_fragment": "Той самий опис події",
                        "explanation": "Збігаються подія, учасники та місце.",
                    }
                ],
            },
        )
        compared_articles = compare_mock.call_args.args[1]
        self.assertEqual(
            compared_articles,
            [{"id": visible.pk, "short_description": visible.sentence_summary}],
        )
        self.assertNotIn("title", compared_articles[0])
        self.assertNotIn("text", compared_articles[0])
        self.assertContains(journal_response, "Короткий опис:")
        self.assertContains(journal_response, "Чому дубль:")

    def test_journal_compare_rejects_empty_text(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:compare_visible_news"),
            {"comparison_text": "", "article_ids": [1]},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Вставте список новин для порівняння.")

    @patch("news.views.rate_news_importance")
    def test_journal_rating_error_keeps_previous_rating(self, rate_mock):
        rate_mock.side_effect = SyntaxControlError("Сервіс ШІ повернув некоректний рейтинг.")
        article = UserNews.objects.create(
            **self.article_data("Already rated news"),
            rating=6,
            created_by=self.user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:rate_article", args=[article.pk]))

        article.refresh_from_db()
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()["ok"])
        self.assertEqual(article.rating, 6)
        self.assertEqual(article.updated_by, self.other_user)

    def test_journal_can_delete_single_news_after_confirmation(self):
        article = UserNews.objects.create(
            **self.article_data("Delete me"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        journal_response = self.client.get(reverse("news:journal"))

        self.assertContains(journal_response, reverse("news:delete_article", args=[article.pk]))
        self.assertContains(journal_response, "news-delete-button")
        self.assertContains(journal_response, "Видалити новину?")
        self.assertContains(journal_response, "Скасувати")
        self.assertContains(journal_response, "Видалити")
        html = journal_response.content.decode()
        metadata_cell = html.split('<td class="news-meta-cell">', 1)[1].split('</td>', 1)[0]
        self.assertIn('news-delete-button', metadata_cell)
        self.assertIn('data-confirm-news-delete', metadata_cell)
        self.assertIn('data-cancel-news-delete', metadata_cell)
        self.assertIn(f'aria-controls="news-delete-confirm-{article.pk}"', metadata_cell)
        actions = html.split('<div class="news-row-actions">', 1)[1].split('</div>', 1)[0]
        self.assertNotIn('news-delete-button', actions)
        self.assertNotContains(journal_response, 'news-delete-confirm-modal')

        get_response = self.client.get(reverse("news:delete_article", args=[article.pk]))
        self.assertEqual(get_response.status_code, 405)
        self.assertTrue(UserNews.objects.filter(pk=article.pk).exists())

        response = self.client.post(reverse("news:delete_article", args=[article.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "deleted_id": article.pk})
        self.assertFalse(UserNews.objects.filter(pk=article.pk).exists())

    def test_user_can_edit_another_users_news_and_is_recorded_as_editor(self):
        article = UserNews.objects.create(
            **self.article_data(),
            created_by=self.other_user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:article_edit", args=[article.pk]),
            self.article_data("Edited by another user"),
        )

        article.refresh_from_db()
        self.assertRedirects(response, reverse("news:journal"))
        self.assertEqual(article.title, "Edited by another user")
        self.assertEqual(article.created_by, self.other_user)
        self.assertEqual(article.updated_by, self.user)

    def test_journal_displays_clickable_source_with_site_icon(self):
        UserNews.objects.create(
            **self.article_data(),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        self.assertContains(response, 'href="https://example.com/original"')
        self.assertContains(response, 'src="https://example.com/favicon.ico"')
        self.assertContains(response, "example.com")

    def test_news_form_contains_live_source_preview(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:article_create"))

        self.assertContains(response, 'id="news-source-preview"')
        self.assertContains(response, 'id="news-source-preview-icon"')
        self.assertContains(response, 'urlInput.addEventListener("input"')
        self.assertContains(response, "news-form-field")
        self.assertContains(response, "news-form-field--source")
        self.assertNotContains(response, "Синтаксичний контроль")
        self.assertContains(response, "Перекласти")
        self.assertContains(response, "Синтаксис")
        self.assertContains(response, "field-ai-action-button")
        self.assertContains(response, "field-undo-button")
        self.assertContains(response, "field-clear-button")
        self.assertContains(response, 'data-clear-target="id_sentence_summary"')
        self.assertContains(response, 'data-clear-target="id_title"')
        self.assertContains(response, 'data-clear-target="id_paragraph_summary"')
        self.assertContains(response, "Поле очищено, але зміни ще не збережено.")
        self.assertContains(response, "previousFieldValues")
        self.assertContains(response, "rememberNewsFieldPreviousValue")
        self.assertContains(response, "rememberManualPreviousValue")
        self.assertContains(response, 'field.addEventListener("beforeinput"')
        self.assertContains(response, "window.rememberNewsFieldPreviousValue?.(field.id, field.value)")
        self.assertContains(response, "auto-resize-textarea")
        self.assertContains(response, "auto-resize-textarea--sentence")
        self.assertContains(response, "resizeNewsTextareas")
        self.assertContains(response, "paragraphSummaryLimit = 600")
        self.assertContains(response, "news-paragraph-summary-too-long")
        self.assertContains(response, "readNewsJsonResponse")
        self.assertContains(
            response,
            "copy-news-field-button",
            count=5,
        )
        self.assertContains(response, "navigator.clipboard")
        self.assertContains(response, 'id="export-word-button"')
        self.assertNotContains(response, "Що виправив ШІ і чому")
        self.assertNotContains(response, "renderCorrections")
        self.assertContains(response, "field-text-action")
        self.assertContains(response, "обробити ШІ")
        self.assertContains(response, 'id="process-source-button"')
        self.assertContains(response, 'id="process-paragraph-ai-button"')
        self.assertContains(response, "Обробити ШІ текст")
        self.assertContains(response, "use_paragraph_text: true")
        self.assertContains(response, 'id="remove-last-paragraph-sentence"')
        self.assertContains(response, "Видалити останнє речення")
        self.assertContains(response, "withoutLastSentence")
        self.assertContains(response, "Останнє речення видалено")
        self.assertContains(response, 'id="id_event_time"')
        self.assertContains(response, 'event_time: document.getElementById("id_event_time")')
        self.assertContains(response, "if (field && !field.value.trim())")

    def test_article_edit_shows_original_rss_title_and_description_under_photo(self):
        source = RSSSource.objects.get(feed_url="https://www.publika.ua/")
        article = UserNews.objects.create(
            **{
                **self.article_data("Processed title"),
                "original_url": "https://example.com/rss-source-news",
            },
            created_by=self.user,
            updated_by=self.user,
        )
        RSSNewsItem.objects.create(
            source=source,
            item_uid="rss-source-news",
            title="Короткий заголовок після парсінга",
            description="Короткий опис\n\nпісля парсінга",
            link=article.original_url,
            published_at=timezone.now(),
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:article_edit", args=[article.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="rss-source-snapshot-text"')
        self.assertContains(response, "Заголовок і опис після RSS-парсингу")
        self.assertContains(response, "publika.ua")
        self.assertContains(response, "Короткий заголовок після парсінга")
        self.assertContains(response, "Короткий опис після парсінга")

    def test_event_time_is_saved_and_shown_after_rating_in_journal(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:article_create"),
            {
                **self.article_data("Подія з відомим часом"),
                "country": "Україна",
                "event_time": "01.09.2026 14:30",
            },
        )

        self.assertRedirects(response, reverse("news:journal"))
        article = UserNews.objects.get(title="Подія з відомим часом")
        self.assertEqual(article.event_time, "01.09.2026 14:30")
        journal_response = self.client.get(reverse("news:journal"))
        self.assertContains(journal_response, "Час події")
        self.assertContains(journal_response, "01.09.2026 14:30")
        journal_html = journal_response.content.decode()
        self.assertLess(journal_html.index("Рейтинг"), journal_html.index("Час події"))

    def test_journal_row_opens_edit_form_without_overriding_links(self):
        article = UserNews.objects.create(
            **self.article_data(),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        edit_url = reverse("news:article_edit", args=[article.pk])
        self.assertContains(response, f'data-edit-url="{edit_url}"')
        self.assertContains(
            response,
            'target.closest("a, button, input, textarea, select, .news-delete-controls")',
        )
        self.assertContains(response, 'data-resizable-hint="false"')
        self.assertContains(response, 'name="selected_articles"')
        self.assertContains(response, "Блокування / видалення")
        self.assertContains(response, 'value="lock"')
        self.assertContains(response, 'value="unlock"')
        self.assertContains(response, 'value="delete"')
        self.assertContains(response, "news-move-button")
        self.assertContains(response, "Перемістити новину вгору")
        self.assertContains(response, "Перемістити новину вниз")
        self.assertContains(response, "Порядок новин можна змінити кнопками")
        self.assertContains(response, 'draggable="true"')
        self.assertContains(response, "news-drag-placeholder")
        self.assertContains(response, 'formData.append("position"')

    def test_move_article_swaps_visible_order(self):
        first = UserNews.objects.create(
            **self.article_data("Перша новина"),
            created_by=self.user,
            updated_by=self.user,
        )
        second = UserNews.objects.create(
            **self.article_data("Друга новина"),
            created_by=self.user,
            updated_by=self.user,
        )
        current_timezone = timezone.get_current_timezone()
        UserNews.objects.filter(pk=first.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 30, 10, 0), current_timezone)
        )
        UserNews.objects.filter(pk=second.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 30, 9, 0), current_timezone)
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:move_article", args=[first.pk]),
            {"direction": "down", "created_date": "2026-06-30"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["moved"])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertGreater(first.sort_order, second.sort_order)
        ordered_titles = list(
            UserNews.objects.filter(pk__in=[first.pk, second.pk])
            .order_by("sort_order", "-created_at", "-id")
            .values_list("title", flat=True)
        )
        self.assertEqual(ordered_titles, [second.title, first.title])

    def test_move_article_to_position_persists_and_keeps_buttons_working(self):
        articles = [
            UserNews.objects.create(
                **self.article_data(title),
                created_by=self.user,
                updated_by=self.user,
            )
            for title in ("A", "B", "C")
        ]
        current_timezone = timezone.get_current_timezone()
        for hour, article in zip((10, 9, 8), articles):
            UserNews.objects.filter(pk=article.pk).update(
                created_at=timezone.make_aware(datetime(2026, 6, 30, hour, 0), current_timezone)
            )
        self.client.force_login(self.user)

        drag_response = self.client.post(
            reverse("news:move_article", args=[articles[2].pk]),
            {"position": "0", "created_date": "2026-06-30"},
        )

        self.assertEqual(drag_response.status_code, 200)
        self.assertTrue(drag_response.json()["moved"])
        ordered_titles = list(
            UserNews.objects.filter(pk__in=[article.pk for article in articles])
            .order_by("sort_order", "-created_at", "-id")
            .values_list("title", flat=True)
        )
        self.assertEqual(ordered_titles, ["C", "A", "B"])
        self.assertEqual(
            list(
                UserNews.objects.filter(pk__in=[article.pk for article in articles])
                .order_by("sort_order")
                .values_list("sort_order", flat=True)
            ),
            [0, 1, 2],
        )

        journal_response = self.client.get(reverse("news:journal"), {"created_date": "2026-06-30"})
        journal_html = journal_response.content.decode()
        rendered_titles = [
            fragment.split("</td>", 1)[0]
            for fragment in journal_html.split('<td class="fw-semibold">')[1:]
        ]
        self.assertEqual([title.strip().split()[0] for title in rendered_titles[:3]], ["C", "A", "B"])

        button_response = self.client.post(
            reverse("news:move_article", args=[articles[0].pk]),
            {"direction": "up", "created_date": "2026-06-30"},
        )

        self.assertEqual(button_response.status_code, 200)
        self.assertTrue(button_response.json()["moved"])
        ordered_titles = list(
            UserNews.objects.filter(pk__in=[article.pk for article in articles])
            .order_by("sort_order", "-created_at", "-id")
            .values_list("title", flat=True)
        )
        self.assertEqual(ordered_titles, ["A", "C", "B"])

    def test_journal_displays_saved_time_in_kyiv_timezone(self):
        article = UserNews.objects.create(
            **self.article_data(),
            created_by=self.user,
            updated_by=self.user,
        )
        UserNews.objects.filter(pk=article.pk).update(
            updated_at=datetime(2026, 6, 21, 6, 10, tzinfo=datetime_timezone.utc)
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        self.assertContains(response, "21.06.2026 09:10")

    @patch("news.views.run_field_text_action")
    def test_field_text_action_updates_single_field_without_saving(self, action_mock):
        action_mock.return_value = {
            "text": "Виправлений заголовок",
            "corrections": [
                {
                    "before": "Заголовок",
                    "after": "Виправлений заголовок",
                    "reason": "Виправлено граматичну помилку.",
                }
            ],
        }
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:field_text_action"),
            data=json.dumps(
                {
                    "field": "title",
                    "action": "shorten",
                    "text": "Заголовок",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), action_mock.return_value)
        action_mock.assert_called_once_with("title", "Заголовок", "shorten")
        self.assertFalse(UserNews.objects.exists())

    @patch("news.ai.requests.post")
    def test_field_text_shorten_requests_rewrite_with_target_length(self, post_mock):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "output": [
                        {
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "text": "Переписаний коротший текст.",
                                            "corrections": [],
                                        },
                                        ensure_ascii=False,
                                    ),
                                }
                            ]
                        }
                    ]
                }

        post_mock.return_value = FakeResponse()

        with self.settings(OPENAI_API_KEY="test-key", OPENAI_SYNTAX_MAX_OUTPUT_TOKENS=8000):
            result = run_field_text_action(
                "paragraph_summary",
                "Оригінальний текст новини для скорочення і повного переписування.",
                "shorten",
            )

        self.assertEqual(result["text"], "Переписаний коротший текст.")
        payload = post_mock.call_args.kwargs["json"]
        request_input = json.loads(payload["input"])
        self.assertEqual(request_input["action"], "shorten")
        self.assertEqual(request_input["target_characters"], 55)
        self.assertEqual(payload["max_output_tokens"], 8000)
        self.assertIn("Повністю перепиши текст", payload["instructions"])
        self.assertIn("85 відсотків", payload["instructions"])

    @patch("news.ai.requests.post")
    def test_news_rating_uses_event_resonance_only(self, post_mock):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "output": [
                        {
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "9",
                                }
                            ]
                        }
                    ]
                }

        post_mock.return_value = FakeResponse()
        created_at = timezone.now() - timedelta(hours=13)

        with self.settings(OPENAI_API_KEY="test-key"):
            rating = rate_news_importance("Резонансна подія", "Опис новини", created_at)

        self.assertEqual(rating, 9)
        payload = post_mock.call_args.kwargs["json"]
        request_input = json.loads(payload["input"])
        self.assertNotIn("freshness", request_input)
        self.assertIn("виключно резонансність події", payload["instructions"])
        self.assertIn("високим суспільним, політичним або медійним резонансом", payload["instructions"])
        self.assertNotIn("12 годин", payload["instructions"])
        self.assertNotIn("військово-політичної ситуації", payload["instructions"])

    @patch("news.ai.requests.post")
    def test_find_duplicate_news_returns_only_allowed_unique_article_ids(self, post_mock):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "output": [
                        {
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "duplicates": [
                                                {
                                                    "article_id": 10,
                                                    "pasted_fragment": "Перший збіг",
                                                    "explanation": "Збігаються місце і дія.",
                                                },
                                                {
                                                    "article_id": 999,
                                                    "pasted_fragment": "Вигаданий ID",
                                                    "explanation": "Неіснуюча новина.",
                                                },
                                                {
                                                    "article_id": 10,
                                                    "pasted_fragment": "Повтор ID",
                                                    "explanation": "Повторна відповідь.",
                                                },
                                            ]
                                        },
                                        ensure_ascii=False,
                                    ),
                                }
                            ]
                        }
                    ]
                }

        post_mock.return_value = FakeResponse()
        displayed_articles = [
            {"id": 10, "short_description": "Опис події"},
            {"id": 11, "short_description": "Інша подія"},
        ]

        with self.settings(OPENAI_API_KEY="test-key"):
            result = find_duplicate_news("Скопійований список", displayed_articles)

        self.assertEqual(
            result,
            [
                {
                    "article_id": 10,
                    "pasted_fragment": "Перший збіг",
                    "explanation": "Збігаються місце і дія.",
                }
            ],
        )
        payload = post_mock.call_args.kwargs["json"]
        request_input = json.loads(payload["input"])
        self.assertEqual(request_input["displayed_news"], displayed_articles)
        self.assertEqual(payload["text"]["format"]["name"], "news_duplicate_comparison")
        self.assertIn("не включай її в duplicates", payload["instructions"])

    @patch("news.ai.requests.post")
    def test_find_duplicate_news_skips_items_explained_as_not_duplicates(self, post_mock):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "output": [
                        {
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "duplicates": [
                                                {
                                                    "article_id": 10,
                                                    "pasted_fragment": "Фрагмент про іншу подію",
                                                    "explanation": (
                                                        "Спільний лише загальний контекст російської загрози з повітря, "
                                                        "але події, країни та обставини різні, тому не повтор."
                                                    ),
                                                }
                                            ]
                                        },
                                        ensure_ascii=False,
                                    ),
                                }
                            ]
                        }
                    ]
                }

        post_mock.return_value = FakeResponse()
        displayed_articles = [
            {"id": 10, "short_description": "Опис події про шахед у Молдові"},
        ]

        with self.settings(OPENAI_API_KEY="test-key"):
            result = find_duplicate_news("Скопійований список", displayed_articles)

        self.assertEqual(result, [])

    @patch("news.ai.requests.post")
    def test_event_time_research_requires_web_search_and_formats_hour_or_range(self, post_mock):
        class FakeResponse:
            def __init__(self, result):
                self.result = result

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "output": [
                        {
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(self.result, ensure_ascii=False),
                                }
                            ]
                        }
                    ]
                }

        post_mock.side_effect = [
            FakeResponse(
                {
                    "date": "2026-09-01",
                    "start_hour": 14,
                    "end_hour": -1,
                    "precision": "exact",
                    "timezone": "Київ",
                }
            ),
            FakeResponse(
                {
                    "date": "2026-09-01",
                    "start_hour": 14,
                    "end_hour": 16,
                    "precision": "range",
                    "timezone": "",
                }
            ),
        ]

        with self.settings(OPENAI_API_KEY="test-key"):
            exact_time = research_event_time(
                "https://example.com/news",
                "Заголовок події",
                "Короткий опис події",
            )
            time_range = research_event_time("", "Інша подія", "Інший короткий опис")

        self.assertEqual(exact_time, "2026-09-01 14:00 (Київ)")
        self.assertEqual(time_range, "2026-09-01 14:00-16:00")
        payload = post_mock.call_args_list[0].kwargs["json"]
        self.assertEqual(payload["tools"], [{"type": "web_search", "search_context_size": "medium"}])
        self.assertEqual(payload["tool_choice"], "required")
        self.assertEqual(payload["include"], ["web_search_call.action.sources"])
        request_input = json.loads(payload["input"])
        self.assertNotIn("article_text", request_input)
        self.assertEqual(request_input["short_description"], "Короткий опис події")
        self.assertIn("Не підмінюй час події часом публікації", payload["instructions"])

    @patch("news.views.run_syntax_control")
    def test_syntax_control_returns_preview_without_saving(self, control_mock):
        control_mock.return_value = {
            "fields": {
                "title": "Виправлений заголовок",
                "sentence_summary": "Виправлене речення.",
                "paragraph_summary": "Виправлений абзац.",
            },
            "corrections": [
                {
                    "field": "title",
                    "before": "Заголовок",
                    "after": "Виправлений заголовок",
                    "reason": "Виправлено граматичну помилку.",
                }
            ],
        }
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:syntax_control"),
            data=json.dumps(
                {
                    "title": "Заголовок",
                    "sentence_summary": "Речення.",
                    "paragraph_summary": "Абзац.",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), control_mock.return_value)
        self.assertFalse(UserNews.objects.exists())

    def test_editorial_style_is_enforced_after_ai_response(self):
        source = 'Росія — це "текст", «інший текст», „третій текст“, РФ, Білорусь, Путін, Лукашенко, Іран, Тегеран, Кремль, Москва, Мінськ, Московська область – Краснодарський край − Алтайський край. У РФ згадали Казань, Владивосток і село Березівка в Росії. Сергій Лавров і Дмитро Пєсков зробили заяви. Міністр РФ Іван Сидоров виступив у Думі. Удар по заводу в Уфі та Пензенській області, підстанція в Люберцях.'

        result = normalize_editorial_style(source)

        self.assertEqual(
            result,
            'росія - це «текст», «інший текст», «третій текст», рф, білорусь, путін, лукашенко, іран, тегеран, кремль, москва, мінськ, московська область - краснодарський край - алтайський край. У рф згадали казань, владивосток і село березівка в росії. сергій лавров і дмитро пєсков зробили заяви. Міністр рф іван сидоров виступив у Думі. Удар по заводу в уфі та пензенській області, підстанція в люберцях.',
        )

    def test_note_records_author_and_is_shown_on_edit_form(self):
        article = UserNews.objects.create(
            **self.article_data(),
            created_by=self.other_user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:note_create", args=[article.pk]),
            {"text": "Перевірити джерело перед публікацією."},
        )

        note = NewsNote.objects.get()
        self.assertRedirects(
            response,
            reverse("news:article_edit", args=[article.pk]),
        )
        self.assertEqual(note.author, self.user)
        self.assertEqual(note.article, article)

        edit_response = self.client.get(
            reverse("news:article_edit", args=[article.pk])
        )
        self.assertContains(edit_response, note.text)
        self.assertContains(edit_response, self.user.username)
        self.assertContains(edit_response, "auto-resize-textarea--note")
        self.assertContains(
            edit_response,
            timezone.localtime(note.created_at).strftime("%d.%m.%Y %H:%M"),
        )

    def test_new_article_form_explains_when_notes_become_available(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:article_create"))

        self.assertContains(response, "Спочатку збережіть новину")
        self.assertContains(response, 'id="news-key-photo"')
        self.assertContains(response, 'id="news-key-photo-link"')
        self.assertContains(response, 'target="_blank"')
        self.assertContains(response, "photoLink.href = sourceUrl")
        self.assertContains(response, reverse("news:source_image"))

    def test_bulk_lock_prevents_editing_until_article_is_unlocked(self):
        article = UserNews.objects.create(
            **self.article_data("Original title"),
            created_by=self.other_user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        self.client.post(
            reverse("news:bulk_action"),
            {"selected_articles": [article.pk], "action": "lock"},
        )
        article.refresh_from_db()
        self.assertTrue(article.is_editing_locked)
        self.assertEqual(article.locked_by, self.user)
        self.assertIsNotNone(article.locked_at)

        edit_response = self.client.get(
            reverse("news:article_edit", args=[article.pk])
        )
        self.assertContains(edit_response, "Редагування заблоковано")
        self.assertContains(edit_response, "disabled")
        self.assertNotContains(edit_response, 'id="process-source-button"')

        self.client.post(
            reverse("news:article_edit", args=[article.pk]),
            self.article_data("Changed while locked"),
        )
        article.refresh_from_db()
        self.assertEqual(article.title, "Original title")

        self.client.post(
            reverse("news:bulk_action"),
            {"selected_articles": [article.pk], "action": "unlock"},
        )
        article.refresh_from_db()
        self.assertFalse(article.is_editing_locked)
        self.assertIsNone(article.locked_by)

    def test_bulk_delete_removes_selected_news_only(self):
        selected_article = UserNews.objects.create(
            **self.article_data("Delete me"),
            created_by=self.user,
            updated_by=self.user,
        )
        remaining_article = UserNews.objects.create(
            **self.article_data("Keep me"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        self.client.post(
            reverse("news:bulk_action"),
            {"selected_articles": [selected_article.pk], "action": "delete"},
        )

        self.assertFalse(UserNews.objects.filter(pk=selected_article.pk).exists())
        self.assertTrue(UserNews.objects.filter(pk=remaining_article.pk).exists())

    def test_bulk_move_to_current_time_skips_locked_news(self):
        movable = UserNews.objects.create(
            **self.article_data("Move to custom time"),
            created_by=self.user,
            updated_by=self.user,
            event_time="Подія відбулася вранці",
        )
        locked = UserNews.objects.create(
            **self.article_data("Do not move locked news"),
            created_by=self.other_user,
            updated_by=self.other_user,
            is_editing_locked=True,
        )
        target_time = timezone.make_aware(
            datetime(2026, 9, 28, 16, 30),
            timezone.get_current_timezone(),
        )
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=target_time):
            response = self.client.post(
                reverse("news:bulk_action"),
                {
                    "selected_articles": [movable.pk, locked.pk],
                    "action": "move_to_current_time",
                },
            )

        self.assertRedirects(response, reverse("news:journal"))
        movable.refresh_from_db()
        locked.refresh_from_db()
        self.assertEqual(movable.created_at, target_time)
        self.assertEqual(movable.event_time, "Подія відбулася вранці")
        self.assertEqual(movable.updated_by, self.user)
        self.assertTrue(locked.is_editing_locked)
        self.assertNotEqual(locked.created_at, target_time)

    def test_bulk_move_to_current_time_sets_created_at_to_now(self):
        article = UserNews.objects.create(
            **self.article_data("Move to current time"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)
        before_request = timezone.now()

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [article.pk],
                "action": "move_to_current_time",
            },
        )

        after_request = timezone.now()
        self.assertRedirects(response, reverse("news:journal"))
        article.refresh_from_db()
        self.assertGreaterEqual(article.created_at, before_request)
        self.assertLessEqual(article.created_at, after_request)

    @patch("news.views.build_news_journal_document")
    @patch("news.views.convert_docx_to_pdf", return_value=b"%PDF-test")
    def test_bulk_move_to_current_time_makes_news_available_to_word_and_pdf_exports(
        self,
        convert_pdf_mock,
        build_document_mock,
    ):
        article = UserNews.objects.create(
            **self.article_data("Moved into report period"),
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_1,
        )
        target_time = timezone.make_aware(
            datetime(2026, 9, 28, 16, 30),
            timezone.get_current_timezone(),
        )
        build_document_mock.return_value = BytesIO(b"docx-test")
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=target_time):
            move_response = self.client.post(
                reverse("news:bulk_action"),
                {
                    "selected_articles": [article.pk],
                    "action": "move_to_current_time",
                },
            )
        self.assertRedirects(move_response, reverse("news:journal"))

        word_response = self.client.post(
            reverse("news:journal_export_word"),
            {"created_date": "2026-09-28"},
        )
        self.assertEqual(word_response.status_code, 200)
        self.assertIn(article, build_document_mock.call_args.args[0])

        build_document_mock.reset_mock()
        build_document_mock.return_value = BytesIO(b"docx-test")
        pdf_response = self.client.post(
            reverse("news:journal_export_pdf"),
            {"created_date": "2026-09-28"},
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response.content, b"%PDF-test")
        self.assertIn(article, build_document_mock.call_args.args[0])
        convert_pdf_mock.assert_called_once_with(b"docx-test")

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_bulk_ai_process_updates_selected_news_empty_fields_only(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        fetch_mock.return_value = "Long article source text."
        generate_mock.return_value = {
            "title": "Заголовок від ШІ",
            "sentence_summary": "Короткий опис від ШІ.",
            "paragraph_summary": "Абзац від ШІ.",
        }
        research_time_mock.return_value = "2026-09-08 12:00"
        empty_article = UserNews.objects.create(
            title="",
            sentence_summary="",
            paragraph_summary="",
            original_url="https://example.com/empty",
            created_by=self.user,
            updated_by=self.user,
        )
        filled_article = UserNews.objects.create(
            title="Ручний заголовок",
            sentence_summary="Ручний короткий опис.",
            paragraph_summary="Ручний абзац.",
            original_url="https://example.com/filled",
            created_by=self.user,
            updated_by=self.user,
        )
        remaining_article = UserNews.objects.create(
            title="",
            sentence_summary="",
            paragraph_summary="",
            original_url="https://example.com/remaining",
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [empty_article.pk, filled_article.pk],
                "action": "ai_process",
            },
        )

        self.assertRedirects(response, reverse("news:journal"))
        empty_article.refresh_from_db()
        filled_article.refresh_from_db()
        remaining_article.refresh_from_db()
        self.assertEqual(empty_article.title, "Заголовок від ШІ")
        self.assertEqual(empty_article.sentence_summary, "Короткий опис від ШІ.")
        self.assertEqual(empty_article.paragraph_summary, "Абзац від ШІ.")
        self.assertEqual(empty_article.event_time, "2026-09-08 12:00")
        self.assertEqual(filled_article.title, "Ручний заголовок")
        self.assertEqual(filled_article.sentence_summary, "Ручний короткий опис.")
        self.assertEqual(filled_article.paragraph_summary, "Ручний абзац.")
        self.assertEqual(filled_article.event_time, "2026-09-08 12:00")
        self.assertEqual(remaining_article.title, "")
        self.assertEqual(fetch_mock.call_count, 2)

    def test_journal_bulk_menu_contains_ai_process_action(self):
        UserNews.objects.create(
            **self.article_data("AI action"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        self.assertContains(response, "Блокування / видалення")
        self.assertContains(response, 'value="ai_process"')
        self.assertContains(response, "Обробити ШІ")
        self.assertContains(response, 'value="move_to_current_time"')
        self.assertContains(response, "Перенести на дату й час")
        self.assertNotContains(response, 'type="datetime-local"')
        self.assertNotContains(response, 'value="move_to_time"')
        self.assertNotContains(response, 'id="news-ai-progress"')
        self.assertNotContains(response, 'id="news-ai-progress-bar"')
        self.assertContains(response, 'id="news-article-bookmarklet"')
        self.assertContains(response, 'id="news-import-article-clipboard"')
        self.assertContains(response, 'id="news-browser-article-texts"')
        self.assertContains(response, 'id="news-ai-counter"')
        self.assertContains(response, 'id="news-ai-counter-value"')
        self.assertContains(response, "`${completed} з ${total}${lastError ?")
        self.assertContains(response, "Сервер повернув HTML замість JSON")
        self.assertContains(response, 'bulkForm.getAttribute("action")')
        self.assertContains(response, "fetch(bulkActionUrl")
        self.assertNotContains(response, "fetch(bulkForm.action")
        self.assertContains(response, "NewsArticle")

    @patch("news.views.process_news_fields")
    def test_bulk_ai_runs_synchronously_with_browser_text(self, process_fields_mock):
        article = UserNews.objects.create(
            **self.article_data("AI progress"),
            created_by=self.user,
            updated_by=self.user,
        )
        process_fields_mock.return_value = (
            {
                "title": "Заголовок від ШІ",
                "sentence_summary": "Короткий опис від ШІ.",
                "paragraph_summary": "Абзац від ШІ.",
            },
            None,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [article.pk],
                "action": "ai_process",
                "browser_article_texts": json.dumps(
                    {
                        str(article.pk): {
                            "url": article.original_url,
                            "text": "Browser supplied article text. " * 10,
                        }
                    }
                ),
            },
        )

        self.assertRedirects(response, reverse("news:journal"))
        process_fields_mock.assert_called_once()
        self.assertEqual(
            process_fields_mock.call_args.kwargs["article_text"],
            ("Browser supplied article text. " * 10).strip(),
        )
        article.refresh_from_db()
        self.assertEqual(article.title, "AI progress")

    @patch("news.views.process_news_fields")
    def test_bulk_ai_ajax_processes_one_article_and_returns_counts(self, process_fields_mock):
        article = UserNews.objects.create(
            **self.article_data("AI counter"),
            created_by=self.user,
            updated_by=self.user,
        )
        process_fields_mock.return_value = (
            {
                "title": "AI counter",
                "sentence_summary": "Оновлений короткий опис.",
                "paragraph_summary": "Оновлений опис новини.",
            },
            None,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [article.pk],
                "action": "ai_process",
                "browser_article_texts": "{}",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(response.json()["result"]["total"], 1)
        self.assertEqual(response.json()["result"]["processed"], 1)

    @patch("news.views.process_news_fields")
    def test_bulk_ai_ajax_returns_article_error_details(self, process_fields_mock):
        article = UserNews.objects.create(
            **self.article_data("AI diagnostic"),
            created_by=self.user,
            updated_by=self.user,
        )
        process_fields_mock.side_effect = SyntaxControlError("Сервіс ШІ відхилив новину.")
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [article.pk],
                "action": "ai_process",
                "browser_article_texts": "{}",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["error_details"][0]["article_id"], article.pk)
        self.assertEqual(result["error_details"][0]["error"], "Сервіс ШІ відхилив новину.")

    def test_bulk_ai_rejects_browser_text_for_different_article_url(self):
        article = UserNews.objects.create(
            **self.article_data("AI browser URL mismatch"),
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:bulk_action"),
            {
                "selected_articles": [article.pk],
                "action": "ai_process",
                "browser_article_texts": json.dumps(
                    {
                        str(article.pk): {
                            "url": "https://censor.net/another-article",
                            "text": "A sufficiently long article body " * 10,
                        }
                    }
                ),
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "URL імпортованого тексту")

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_process_news_fields_prefers_browser_supplied_article_text(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        browser_text = "Browser article body."
        generate_mock.return_value = {
            "title": "Заголовок",
            "sentence_summary": "Короткий опис.",
            "paragraph_summary": "Опис в абзаці.",
        }

        process_news_fields(
            "https://censor.net/news/example",
            current_country="Молдова",
            current_event_time="2026-09-27",
            article_text=browser_text,
        )

        fetch_mock.assert_not_called()
        generate_mock.assert_called_once_with("https://censor.net/news/example", browser_text)
        research_time_mock.assert_not_called()

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_process_source_returns_generated_fields_without_saving(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        fetch_mock.return_value = "Long article source text. " * 30
        generate_mock.return_value = {
            "title": "Короткий заголовок",
            "sentence_summary": "Головне повідомлення в одному реченні.",
            "paragraph_summary": "Головне зі статті, оформлене в абзац.",
        }
        research_time_mock.return_value = "2026-09-01 близько 03:00"
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:process_source"),
            data=json.dumps({"original_url": "https://example.com/news"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["fields"],
            {
                **generate_mock.return_value,
                "country": "Інше",
                "event_time": "2026-09-01 близько 03:00",
            },
        )
        fetch_mock.assert_called_once_with("https://example.com/news")
        generate_mock.assert_called_once_with(
            "https://example.com/news",
            fetch_mock.return_value,
        )
        research_time_mock.assert_called_once_with(
            "https://example.com/news",
            "Короткий заголовок",
            "Головне повідомлення в одному реченні.",
        )
        self.assertFalse(UserNews.objects.exists())

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_process_source_uses_paragraph_text_without_fetching_url(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        paragraph_text = "Вихідний текст короткого опису для повторної обробки ШІ."
        generate_mock.return_value = {
            "title": "Заголовок із тексту",
            "sentence_summary": "Короткий опис із тексту.",
            "paragraph_summary": "Перероблений абзац.",
        }
        research_time_mock.return_value = "2026-09-30"
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:process_source"),
            data=json.dumps(
                {
                    "original_url": "https://example.com/news",
                    "paragraph_summary": paragraph_text,
                    "use_paragraph_text": True,
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        fetch_mock.assert_not_called()
        generate_mock.assert_called_once_with("https://example.com/news", paragraph_text)
        self.assertEqual(response.json()["fields"]["title"], "Заголовок із тексту")

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_process_source_does_not_replace_manual_event_time(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        fetch_mock.return_value = "Текст джерела"
        generate_mock.return_value = {
            "title": "Заголовок",
            "sentence_summary": "Короткий опис.",
            "paragraph_summary": "Опис в абзаці.",
        }
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:process_source"),
            data=json.dumps(
                {
                    "original_url": "https://example.com/news",
                    "event_time": "2026-09-01 08:00",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("event_time", response.json()["fields"])
        research_time_mock.assert_not_called()

    @patch("news.views.research_event_time")
    @patch("news.views.generate_news_fields")
    @patch("news.views.fetch_article_text")
    def test_process_source_keeps_generated_fields_when_time_search_fails(
        self,
        fetch_mock,
        generate_mock,
        research_time_mock,
    ):
        fetch_mock.return_value = "Текст джерела"
        generate_mock.return_value = {
            "title": "Заголовок",
            "sentence_summary": "Короткий опис.",
            "paragraph_summary": "Опис в абзаці.",
        }
        research_time_mock.side_effect = SyntaxControlError("Пошук часу недоступний.")
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:process_source"),
            data=json.dumps({"original_url": "https://example.com/news"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["fields"]["title"], "Заголовок")
        self.assertEqual(response.json()["warning"], "Пошук часу недоступний.")

    @patch("news.views.research_event_time")
    @patch("news.views.fetch_article_text")
    def test_process_source_extracts_country_from_existing_summary_without_url(
        self,
        fetch_mock,
        research_time_mock,
    ):
        research_time_mock.return_value = "2026-09-01 близько 09:00"
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:process_source"),
            data=json.dumps(
                {
                    "country": "",
                    "sentence_summary": "США підтвердили нові заяви щодо безпеки.",
                    "paragraph_summary": "",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["fields"],
            {
                "country": "США",
                "event_time": "2026-09-01 близько 09:00",
            },
        )
        research_time_mock.assert_called_once_with(
            "",
            "",
            "США підтвердили нові заяви щодо безпеки.",
        )
        fetch_mock.assert_not_called()

    @patch("news.views.fetch_article_image_url")
    def test_source_image_returns_key_photo_from_original_link(self, image_mock):
        image_mock.return_value = "https://example.com/photo.jpg"
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:source_image"),
            data=json.dumps({"original_url": "https://example.com/news"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["image_url"], "https://example.com/photo.jpg")
        image_mock.assert_called_once_with("https://example.com/news")

    @patch("news.source.requests.get")
    @patch("news.source.socket.getaddrinfo")
    def test_source_image_returns_direct_image_url(self, getaddrinfo_mock, get_mock):
        image_url = "https://static.gazeta.ua/img2/cache/preview/1256/1256542_w_450.jpg?v=0&g=3"
        getaddrinfo_mock.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))
        ]
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:source_image"),
            data=json.dumps({"original_url": image_url}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["image_url"], image_url)
        get_mock.assert_not_called()

    def test_source_processing_rejects_local_addresses(self):
        with self.assertRaises(SourceFetchError):
            validate_public_url("http://127.0.0.1/private")

    @patch("news.source.requests.Session")
    def test_source_fetch_uses_browser_like_headers(self, session_class_mock):
        class FakeResponse:
            is_redirect = False
            is_permanent_redirect = False
            status_code = 200
            url = "https://example.com/news"
            headers = {"Content-Type": "text/html; charset=utf-8"}
            encoding = "utf-8"

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size=16384):
                yield b"<html><body>Long public article text.</body></html>"

            def close(self):
                return None

        session = session_class_mock.return_value
        session.get.return_value = FakeResponse()

        fetch_article_page("https://example.com/news")

        headers = session.get.call_args.kwargs["headers"]
        self.assertIn("Mozilla/5.0", headers["User-Agent"])
        self.assertIn("Chrome/", headers["User-Agent"])
        self.assertIn("text/html", headers["Accept"])
        self.assertIn("uk-UA", headers["Accept-Language"])
        self.assertEqual(headers["Accept-Encoding"], "gzip, deflate")
        self.assertEqual(headers["Connection"], "keep-alive")
        self.assertEqual(headers["Referer"], "https://example.com/")
        session.close.assert_called_once()

    @patch("news.source.requests.Session")
    def test_source_fetch_retries_403_once_with_fallback_headers(self, session_class_mock):
        class FakeResponse:
            is_redirect = False
            is_permanent_redirect = False
            url = "https://example.com/news"
            encoding = "utf-8"

            def __init__(self, status_code, body=b""):
                self.status_code = status_code
                self.body = body
                self.headers = {"Content-Type": "text/html; charset=utf-8"}

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(str(self.status_code))

            def iter_content(self, chunk_size=16384):
                yield self.body

            def close(self):
                return None

        session = session_class_mock.return_value
        session.get.side_effect = [
            FakeResponse(403),
            FakeResponse(200, b"<html><body>Public article text.</body></html>"),
        ]

        final_url, _content_type, _page_text = fetch_article_page("https://example.com/news")

        self.assertEqual(final_url, "https://example.com/news")
        self.assertEqual(session.get.call_count, 2)
        retry_headers = session.get.call_args_list[1].kwargs["headers"]
        self.assertEqual(retry_headers["Sec-Fetch-Mode"], "navigate")

    @patch("news.source.requests.Session")
    def test_source_fetch_follows_checked_redirect_and_returns_final_url(self, session_class_mock):
        class FakeResponse:
            encoding = "utf-8"

            def __init__(self, status_code, url, headers, body=b""):
                self.status_code = status_code
                self.url = url
                self.headers = headers
                self.body = body
                self.is_redirect = status_code in {301, 302, 303, 307, 308}
                self.is_permanent_redirect = status_code in {301, 308}

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size=16384):
                yield self.body

            def close(self):
                return None

        session = session_class_mock.return_value
        session.get.side_effect = [
            FakeResponse(302, "https://example.com/news", {"Location": "https://example.org/story"}),
            FakeResponse(
                200,
                "https://example.org/story",
                {"Content-Type": "text/html; charset=utf-8"},
                b"<html><body>Redirected article text.</body></html>",
            ),
        ]

        final_url, _content_type, _page_text = fetch_article_page("https://example.com/news")

        self.assertEqual(final_url, "https://example.org/story")
        self.assertEqual(session.get.call_count, 2)

    @patch("news.source.requests.Session")
    def test_source_fetch_returns_friendly_timeout_error(self, session_class_mock):
        session_class_mock.return_value.get.side_effect = requests.exceptions.Timeout("timed out")

        with self.assertRaisesMessage(SourceFetchError, "Сайт не відповів вчасно"):
            fetch_article_page("https://example.com/news")

    def test_ai_source_prompt_requests_three_unnumbered_headlines(self):
        self.assertIn("\u0440\u0456\u0432\u043d\u043e \u0442\u0440\u0438", GENERATE_NEWS_INSTRUCTIONS)
        self.assertIn("\u0431\u0435\u0437 \u043d\u0443\u043c\u0435\u0440\u0430\u0446\u0456\u0457", GENERATE_NEWS_INSTRUCTIONS)
        self.assertNotIn("1.", GENERATE_NEWS_INSTRUCTIONS)
        self.assertNotIn("2.", GENERATE_NEWS_INSTRUCTIONS)
        self.assertNotIn("3.", GENERATE_NEWS_INSTRUCTIONS)

    def test_title_variants_have_no_numbering(self):
        source = "1. ?????? ?????????\n2) ?????? ?????????\n?????? ?????????"

        self.assertEqual(
            normalize_title_variants(source),
            "?????? ?????????\n?????? ?????????\n?????? ?????????",
        )

    def test_ai_source_prompt_requests_factual_bullet_points(self):
        self.assertIn("всі основні факти", GENERATE_NEWS_INSTRUCTIONS)
        self.assertIn("дати, числа, суми, відсотки", GENERATE_NEWS_INSTRUCTIONS)
        self.assertIn("без «-»", GENERATE_NEWS_INSTRUCTIONS)
        self.assertNotIn("час самої події", GENERATE_NEWS_INSTRUCTIONS)

    def test_paragraph_points_have_no_markers_indents_or_empty_lines(self):
        source = "- Перший факт.\n\n  • Другий факт.\n   Третій факт."

        self.assertEqual(
            normalize_paragraph_points(source),
            "Перший факт.\nДругий факт.\nТретій факт.",
        )

    def test_syntax_control_translates_before_language_correction(self):
        translation_step = SYSTEM_INSTRUCTIONS.index("Етап 1 - переклад")
        syntax_step = SYSTEM_INSTRUCTIONS.index("Етап 2 - синтаксичний")
        self.assertLess(translation_step, syntax_step)
        self.assertIn("не заповнюй порожні поля", SYSTEM_INSTRUCTIONS)
        self.assertEqual(OUTPUT_SCHEMA["properties"]["corrections"]["maxItems"], 12)

    def test_journal_can_search_and_filter_by_created_date(self):
        first = UserNews.objects.create(
            **self.article_data("Перша унікальна новина"),
            created_by=self.user,
            updated_by=self.user,
        )
        second = UserNews.objects.create(
            **self.article_data("Друга новина"),
            created_by=self.other_user,
            updated_by=self.other_user,
        )
        self.client.force_login(self.user)

        search_response = self.client.get(
            reverse("news:journal"),
            {"q": "унікальна"},
        )
        self.assertContains(search_response, first.title)
        self.assertNotContains(search_response, second.title)

        UserNews.objects.filter(pk=first.pk).update(
            created_at=datetime(2026, 6, 20, 10, 0, tzinfo=datetime_timezone.utc)
        )
        UserNews.objects.filter(pk=second.pk).update(
            created_at=datetime(2026, 6, 21, 10, 0, tzinfo=datetime_timezone.utc)
        )
        date_response = self.client.get(
            reverse("news:journal"),
            {"created_date": "2026-06-21"},
        )
        self.assertNotContains(date_response, first.title)
        self.assertContains(date_response, second.title)
        self.assertContains(date_response, 'id="news-journal-search"')
        self.assertContains(date_response, 'id="news-created-date"')
        self.assertContains(date_response, "news-bulk-actions-menu")
        self.assertContains(date_response, 'data-bs-toggle="dropdown"')

    def test_journal_defaults_to_today_and_previous_day_after_16(self):
        current_date = timezone.localdate()
        current_timezone = timezone.get_current_timezone()

        def local_datetime(day, hour, minute=0):
            return timezone.make_aware(
                datetime.combine(day, time(hour=hour, minute=minute)),
                current_timezone,
            )

        before_window = UserNews.objects.create(
            **self.article_data("Вчора до шістнадцятої"),
            created_by=self.user,
            updated_by=self.user,
        )
        after_window = UserNews.objects.create(
            **self.article_data("Вчора після шістнадцятої"),
            created_by=self.user,
            updated_by=self.user,
        )
        today = UserNews.objects.create(
            **self.article_data("Сьогоднішня новина"),
            created_by=self.user,
            updated_by=self.user,
        )
        older = UserNews.objects.create(
            **self.article_data("Стара новина"),
            created_by=self.user,
            updated_by=self.user,
        )
        UserNews.objects.filter(pk=before_window.pk).update(
            created_at=local_datetime(current_date - timedelta(days=1), 15, 59)
        )
        UserNews.objects.filter(pk=after_window.pk).update(
            created_at=local_datetime(current_date - timedelta(days=1), 16, 1)
        )
        UserNews.objects.filter(pk=today.pk).update(
            created_at=local_datetime(current_date, 10)
        )
        UserNews.objects.filter(pk=older.pk).update(
            created_at=local_datetime(current_date - timedelta(days=2), 18)
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("news:journal"))

        self.assertNotContains(response, before_window.title)
        self.assertContains(response, after_window.title)
        self.assertContains(response, today.title)
        self.assertNotContains(response, older.title)

    def test_journal_marks_news_outside_current_report_period(self):
        current_timezone = timezone.get_current_timezone()
        current_moment = timezone.make_aware(
            datetime(2026, 6, 30, 17, 0),
            current_timezone,
        )
        outside_report = UserNews.objects.create(
            **self.article_data("Поза поточними звітами"),
            created_by=self.user,
            updated_by=self.user,
        )
        inside_report = UserNews.objects.create(
            **self.article_data("У поточному звіті"),
            created_by=self.user,
            updated_by=self.user,
        )
        UserNews.objects.filter(pk=outside_report.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 30, 15, 0), current_timezone)
        )
        UserNews.objects.filter(pk=inside_report.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 30, 16, 30), current_timezone)
        )
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=current_moment):
            response = self.client.get(reverse("news:journal"))

        content = response.content.decode()
        outside_row_start = content.index('aria-label="Редагувати: Поза поточними звітами"')
        outside_tr_start = content.rfind("<tr", 0, outside_row_start)
        outside_tr = content[outside_tr_start:outside_row_start]
        inside_row_start = content.index('aria-label="Редагувати: У поточному звіті"')
        inside_tr_start = content.rfind("<tr", 0, inside_row_start)
        inside_tr = content[inside_tr_start:inside_row_start]
        self.assertIn("news-journal-row--outside-report", outside_tr)
        self.assertNotIn("news-journal-row--outside-report", inside_tr)

    def test_word_export_contains_current_form_values(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("news:export_word"),
            {
                "original_url": "https://example.com/original-news",
                "sentence_summary": "  Short   factual summary.  ",
                "title": "  1. First headline\n\n    2. Second headline",
                "paragraph_summary": "  - First fact.\n\n    - Second fact.",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertIn("news.docx", response["Content-Disposition"])

        document = Document(BytesIO(response.content))
        document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertIn("  Short   factual summary.  ", document_text)
        self.assertIn("First headline", document_text)
        self.assertIn("First fact.", document_text)
        external_targets = [
            relationship.target_ref
            for relationship in document.part.rels.values()
            if relationship.is_external
        ]
        self.assertIn("https://example.com/original-news", external_targets)

    @patch("news.word_export.draw_bar_panel")
    def test_warship_chart_includes_ground_robotic_complexes(self, draw_panel_mock):
        build_warship_chart_image(
            {
                "stats": {"personnel_units": 1000, "atgm_srbm_systems": 1664},
                "increase": {"personnel_units": 1, "atgm_srbm_systems": 3},
            }
        )

        panel_items = [call.args[3] for call in draw_panel_mock.call_args_list]
        flattened_items = [item for items in panel_items for item in items]
        self.assertIn(("НРК", 1664), flattened_items)
        self.assertIn(("НРК", 3), flattened_items)
    @patch("news.views.timezone.localdate")
    @patch("news.word_export.fetch_losses_for_date")
    def test_journal_word_export_contains_all_news_for_selected_date(self, losses_mock, localdate_mock):
        localdate_mock.return_value = date(2026, 7, 1)
        losses_mock.return_value = {
            "date": "2026-06-21",
            "day": 1214,
            "stats": {
                "personnel_units": 1000000,
                "tanks": 10999,
                "uav_systems": 42000,
            },
            "increase": {
                "personnel_units": 1000,
                "tanks": 5,
                "uav_systems": 120,
            },
        }
        first = UserNews.objects.create(
            **self.article_data("  First   daily   news  "),
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_1,
        )
        second = UserNews.objects.create(
            **{
                **self.article_data("Second daily news"),
                "paragraph_summary": "  Second   paragraph summary.\n\n  Extra   detail.  ",
            },
            created_by=self.other_user,
            updated_by=self.other_user,
            wide_output=UserNews.WIDE_OUTPUT_2,
        )
        conclusion = UserNews.objects.create(
            **{
                **self.article_data("Conclusion daily news"),
                "paragraph_summary": "Conclusion paragraph.\n\nSecond conclusion paragraph",
            },
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_CONCLUSION,
        )
        not_marked = UserNews.objects.create(
            **self.article_data("Not marked news"),
            created_by=self.user,
            updated_by=self.user,
        )
        before_window = UserNews.objects.create(
            **self.article_data("Before 16 news"),
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_1,
        )
        after_window = UserNews.objects.create(
            **self.article_data("After next 16 news"),
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_1,
        )
        current_timezone = timezone.get_current_timezone()
        UserNews.objects.filter(pk__in=[first.pk, second.pk, conclusion.pk, not_marked.pk]).update(
            created_at=timezone.make_aware(datetime(2026, 6, 21, 17, 0), current_timezone)
        )
        UserNews.objects.filter(pk=before_window.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 21, 15, 59), current_timezone)
        )
        UserNews.objects.filter(pk=after_window.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 22, 16, 0), current_timezone)
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:journal_export_word"),
            {
                "created_date": "2026-06-21",
            },
        )

        self.assertEqual(response.status_code, 200)
        content_disposition = unquote(response["Content-Disposition"])
        self.assertIn("Інформаційне зведення станом на 01.07.2026 р..docx", content_disposition)
        document = Document(BytesIO(response.content))
        self.assertEqual(len(document.tables), 1)
        self.assertAlmostEqual(document.sections[0].right_margin, Cm(0.5), delta=500)
        table = document.tables[0]
        table_text = "\n".join(
            "\t".join(cell.text for cell in row.cells) for row in table.rows
        )
        row_texts = ["\t".join(cell.text for cell in row.cells) for row in table.rows]
        politics_heading_index = next(
            index
            for index, row_text in enumerate(row_texts)
            if "ПОДІЇ СУСПІЛЬНО-ПОЛІТИЧНОЇ ОБСТАНОВКИ" in row_text
        )
        conclusion_heading_index = next(
            index
            for index, row_text in enumerate(row_texts)
            if "ВИСНОВКИ" in row_text
        )
        self.assertTrue(all(not cell.text.strip() for cell in table.rows[politics_heading_index - 1].cells))
        self.assertTrue(all(not cell.text.strip() for cell in table.rows[conclusion_heading_index - 1].cells))
        blank_rows_before_conclusion = 0
        row_index = conclusion_heading_index - 1
        while row_index >= 0 and all(
            not cell.text.strip() for cell in table.rows[row_index].cells
        ):
            blank_rows_before_conclusion += 1
            row_index -= 1
        self.assertEqual(blank_rows_before_conclusion, 1)
        for heading_index in (politics_heading_index, conclusion_heading_index):
            heading_row = table.rows[heading_index]
            self.assertIsNotNone(heading_row._tr.trPr.find(qn("w:cantSplit")))
            for cell in heading_row.cells:
                for paragraph in cell.paragraphs:
                    self.assertTrue(paragraph.paragraph_format.keep_with_next)
        self.assertEqual(table.rows[0].cells[0].text.strip(), "1214")
        self.assertNotIn("1540", table.rows[0].cells[0].text)
        self.assertNotIn("*\u0417\u0410\u0413\u041e\u041b\u041e\u0412\u041e\u041a*", table_text)
        self.assertNotIn("\u041a\u043e\u0440\u043e\u0442\u043a\u0438\u0439 \u043e\u043f\u0438\u0441 \u0432 \u0430\u0431\u0437\u0430\u0446\u0456*", table_text)
        self.assertEqual(table.rows[4].cells[0].text, "  First   daily   news.  ")
        self.assertAlmostEqual(table.rows[4].cells[0].width, Cm(6), delta=1000)
        self.assertAlmostEqual(table.rows[4].cells[1].width, Cm(13.7), delta=5000)
        self.assertTrue(
            all(run.bold for run in table.rows[4].cells[0].paragraphs[0].runs if run.text)
        )
        self.assertTrue(
            all(not run.bold for run in table.rows[4].cells[1].paragraphs[0].runs if run.text)
        )
        self.assertIn("  First   daily   news.  ", table_text)
        self.assertLess(
            table_text.index("ЩОДО ЗБРОЙНОЇ АГРЕСІЇ РФ"),
            table_text.index("  First   daily   news.  "),
        )
        self.assertLess(
            table_text.index("  First   daily   news.  "),
            table_text.index("ПОДІЇ СУСПІЛЬНО-ПОЛІТИЧНОЇ ОБСТАНОВКИ"),
        )
        self.assertIn("  First", table_text)
        self.assertIn("daily   news", table_text)
        self.assertIn("A short paragraph describing the news.", table_text)
        self.assertIn("Second daily news. ", table_text)
        self.assertLess(
            table_text.index("ПОДІЇ СУСПІЛЬНО-ПОЛІТИЧНОЇ ОБСТАНОВКИ"),
            table_text.index("Second daily news. "),
        )
        self.assertLess(table_text.index("Second daily news. "), table_text.index("ВИСНОВКИ"))
        self.assertIn("  Second   paragraph summary.", table_text)
        self.assertIn("  Extra   detail.  ", table_text)
        self.assertIn("Conclusion paragraph.", table_text)
        self.assertIn("Second conclusion paragraph.", table_text)
        self.assertNotIn("Conclusion daily news", table_text)
        self.assertLess(table_text.index("ВИСНОВКИ"), table_text.index("Conclusion paragraph."))
        conclusion_rows = table.rows[conclusion_heading_index + 1:]
        self.assertGreaterEqual(len(conclusion_rows), 3)
        self.assertEqual(conclusion_rows[0].cells[0].text.strip(), "")
        self.assertEqual(conclusion_rows[0].cells[1].text.strip(), "Conclusion paragraph.")
        self.assertTrue(all(not cell.text.strip() for cell in conclusion_rows[1].cells))
        self.assertEqual(conclusion_rows[2].cells[0].text.strip(), "")
        self.assertEqual(conclusion_rows[2].cells[1].text.strip(), "Second conclusion paragraph.")
        self.assertEqual(len(conclusion_rows), 3)
        self.assertEqual(table.rows[-1].cells[1].text.strip(), "Second conclusion paragraph.")
        self.assertEqual(len(document.paragraphs), 2)
        self.assertEqual(document.paragraphs[0].text, "")
        self.assertNotIn(not_marked.title, table_text)
        self.assertNotIn(before_window.title, table_text)
        self.assertNotIn(after_window.title, table_text)
        self.assertNotIn(first.sentence_summary, table_text)
        document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertNotIn("Втрати рф у війні проти України", document_text)
        self.assertNotIn("Дані russianwarship.rip станом на 2026-06-21, 1214-й день", document_text)
        losses_mock.assert_called_once_with(date(2026, 6, 21))
        self.assertEqual(document.styles["Normal"].font.name, "Times New Roman")
        self.assertEqual(document.styles["Normal"].font.size.pt, 14)
        title_cell_runs = table.rows[4].cells[0].paragraphs[0].runs
        paragraph_cell_runs = table.rows[4].cells[1].paragraphs[0].runs
        self.assertTrue(title_cell_runs)
        self.assertTrue(all(run.bold for run in title_cell_runs if run.text))
        self.assertTrue(
            all(run.font.name == "Calibri" and run.font.size.pt == 14 for run in title_cell_runs if run.text)
        )
        self.assertTrue(
            all(run.font.name == "Calibri" and run.font.size.pt == 14 for run in paragraph_cell_runs if run.text)
        )
        with ZipFile(BytesIO(response.content)) as archive:
            document_xml = archive.read("word/document.xml")
            media_files = [
                name
                for name in archive.namelist()
                if name.startswith("word/media/") and name.endswith(".png")
            ]
        self.assertNotIn(b'w:type="page"', document_xml)
        self.assertIn(b"<w:cantSplit", document_xml)
        self.assertTrue(media_files)

        journal_response = self.client.get(
            reverse("news:journal"),
            {"created_date": "2026-06-21"},
        )
        self.assertContains(journal_response, "Word")
        self.assertContains(journal_response, reverse("news:journal_export_word"))
        self.assertContains(journal_response, "PDF")
        self.assertContains(journal_response, reverse("news:journal_export_pdf"))
        self.assertContains(journal_response, "selected-short-word")
        self.assertContains(journal_response, "selected-short-presentation")
        self.assertContains(journal_response, "📊 Презентація")

    @patch("news.views.timezone.localdate")
    @patch("news.word_export.fetch_losses_for_date")
    @patch("news.views.convert_docx_to_pdf")
    def test_journal_pdf_export_uses_same_news_data_as_word_export(self, convert_mock, losses_mock, localdate_mock):
        localdate_mock.return_value = date(2026, 7, 1)
        losses_mock.return_value = {
            "date": "2026-06-21",
            "day": 1214,
            "stats": {},
            "increase": {},
        }
        convert_mock.return_value = b"%PDF-1.4\nmock pdf"
        article = UserNews.objects.create(
            **self.article_data("PDF daily news"),
            created_by=self.user,
            updated_by=self.user,
            wide_output=UserNews.WIDE_OUTPUT_1,
        )
        current_timezone = timezone.get_current_timezone()
        UserNews.objects.filter(pk=article.pk).update(
            created_at=timezone.make_aware(datetime(2026, 6, 21, 17, 0), current_timezone)
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:journal_export_pdf"),
            {
                "created_date": "2026-06-21",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        content_disposition = unquote(response["Content-Disposition"])
        self.assertIn("Інформаційне зведення станом на 01.07.2026 р..pdf", content_disposition)
        self.assertEqual(response.content, b"%PDF-1.4\nmock pdf")
        convert_mock.assert_called_once()
        converted_document = Document(BytesIO(convert_mock.call_args.args[0]))
        table_text = "\n".join(
            "\t".join(cell.text for cell in row.cells) for row in converted_document.tables[0].rows
        )
        self.assertIn("PDF daily news", table_text)
        losses_mock.assert_called_once_with(date(2026, 6, 21))

    @patch("news.views.shutil.which")
    @patch("news.views.subprocess.run")
    def test_docx_to_pdf_uses_isolated_libreoffice_profile(self, run_mock, which_mock):
        which_mock.return_value = "soffice"

        def fake_run(command, **kwargs):
            output_dir = Path(command[command.index("--outdir") + 1])
            (output_dir / "news.pdf").write_bytes(b"%PDF-1.4\nfake")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        run_mock.side_effect = fake_run

        pdf_bytes = convert_docx_to_pdf(b"docx bytes")

        self.assertEqual(pdf_bytes, b"%PDF-1.4\nfake")
        command = run_mock.call_args.args[0]
        kwargs = run_mock.call_args.kwargs
        self.assertIn("--headless", command)
        self.assertIn("--nofirststartwizard", command)
        self.assertTrue(any(str(item).startswith("-env:UserInstallation=file:///") for item in command))
        self.assertIn("env", kwargs)
        self.assertIn("home", kwargs["env"]["HOME"])
        self.assertIn("cache", kwargs["env"]["XDG_CACHE_HOME"])
        self.assertIn("config", kwargs["env"]["XDG_CONFIG_HOME"])
        self.assertIn("runtime", kwargs["env"]["XDG_RUNTIME_DIR"])

    def test_selected_short_word_contains_only_checked_short_descriptions(self):
        selected = UserNews.objects.create(
            **{
                **self.article_data("Selected hidden title"),
                "sentence_summary": "\u0423 \u041a\u0438\u0454\u0432\u0456 \u0442\u0430 \u0412\u0430\u0448\u0438\u043d\u0433\u0442\u043e\u043d\u0456 \u043f\u043e\u0432\u0456\u0434\u043e\u043c\u0438\u043b\u0438 \u043f\u0440\u043e \u0433\u043e\u043b\u043e\u0432\u043d\u0443 \u043f\u043e\u0434\u0456\u044e.",
                "country": "Польща",
                "attachment": SimpleUploadedFile(
                    "news.gif",
                    b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
                    content_type="image/gif",
                ),
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        second_selected = UserNews.objects.create(
            **{
                **self.article_data("Інший заголовок"),
                "sentence_summary": "\u0423 \u043c\u043e\u0441\u043a\u0432\u0456 \u0437\u0430\u044f\u0432\u0438\u043b\u0438 \u043f\u0440\u043e \u043d\u043e\u0432\u0456 \u0440\u0456\u0448\u0435\u043d\u043d\u044f.",
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        eu_selected = UserNews.objects.create(
            **{
                **self.article_data("EU hidden title"),
                "sentence_summary": "\u0404\u0432\u0440\u043e\u0441\u043e\u044e\u0437 \u043e\u0433\u043e\u043b\u043e\u0441\u0438\u0432 \u043f\u0440\u043e \u043d\u043e\u0432\u0438\u0439 \u043f\u0430\u043a\u0435\u0442 \u0434\u043e\u043f\u043e\u043c\u043e\u0433\u0438.",
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        us_selected = UserNews.objects.create(
            **{
                **self.article_data("US hidden title"),
                "sentence_summary": "\u0421\u0428\u0410 \u043f\u0456\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b\u0438 \u043d\u043e\u0432\u0456 \u0437\u0430\u044f\u0432\u0438 \u0449\u043e\u0434\u043e \u0431\u0435\u0437\u043f\u0435\u043a\u0438.",
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        not_selected = UserNews.objects.create(
            **{
                **self.article_data("Невибрана новина"),
                "sentence_summary": "Цього опису не має бути.",
            },
            created_by=self.user,
            updated_by=self.user,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("news:selected_short_descriptions_word"),
            {},
        )

        self.assertEqual(response.status_code, 200)
        document = Document(BytesIO(response.content))
        document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertIn("*\u0413\u043e\u043b\u043e\u0432\u043d\u0456 \u043f\u043e\u0434\u0456\u0457 \u0432 \u0423\u043a\u0440\u0430\u0457\u043d\u0456 \u0442\u0430 \u0441\u0432\u0456\u0442\u0456*", document_text)
        self.assertRegex(
            document.paragraphs[1].text,
            r"^станом на \d{2}\.\d{2}\.\d{4}$",
        )
        self.assertNotIn("*станом на", document_text)
        self.assertEqual(document.paragraphs[2].text, "")
        self.assertIsNone(document.paragraphs[0].alignment)
        self.assertIsNone(document.paragraphs[1].alignment)
        self.assertIn(selected.sentence_summary, document_text)
        self.assertIn("\u0423 \u043c\u043e\u0441\u043a\u0432\u0456 \u0437\u0430\u044f\u0432\u0438\u043b\u0438 \u043f\u0440\u043e \u043d\u043e\u0432\u0456 \u0440\u0456\u0448\u0435\u043d\u043d\u044f.", document_text)
        self.assertIn("*Польща*", document_text)
        self.assertIn("*\u0440\u0444*", document_text)
        self.assertIn("*\u0421\u0428\u0410*", document_text)
        self.assertIn("*\u0404\u0421*", document_text)
        self.assertNotIn("*\u0440\u043e\u0441\u0456\u044f*", document_text)
        paragraph_texts = [paragraph.text for paragraph in document.paragraphs]
        self.assertLess(paragraph_texts.index("*\u0440\u0444*"), paragraph_texts.index("*\u0421\u0428\u0410*"))
        self.assertLess(paragraph_texts.index("*\u0421\u0428\u0410*"), paragraph_texts.index("*\u0404\u0421*"))
        self.assertLess(
            paragraph_texts.index("*Польща*"),
            paragraph_texts.index(selected.sentence_summary),
        )
        self.assertLess(
            paragraph_texts.index("*\u0440\u0444*"),
            paragraph_texts.index("\u0423 \u043c\u043e\u0441\u043a\u0432\u0456 \u0437\u0430\u044f\u0432\u0438\u043b\u0438 \u043f\u0440\u043e \u043d\u043e\u0432\u0456 \u0440\u0456\u0448\u0435\u043d\u043d\u044f."),
        )
        self.assertEqual(paragraph_texts.count("*Польща*"), 1)
        self.assertEqual(paragraph_texts.count("*\u0440\u0444*"), 1)
        self.assertEqual(paragraph_texts.count("*\u0421\u0428\u0410*"), 1)
        self.assertEqual(paragraph_texts.count("*\u0404\u0421*"), 1)
        self.assertNotIn(not_selected.sentence_summary, document_text)
        self.assertNotIn(selected.title, document_text)
        self.assertNotIn(selected.original_url, document_text)
        self.assertEqual(document.styles["Normal"].font.name, "Times New Roman")
        self.assertEqual(document.styles["Normal"].font.size.pt, 14)
        self.assertTrue(
            all(paragraph.style.name != "List Number" for paragraph in document.paragraphs)
        )
        self.assertTrue(
            all(
                run.font.name == "Times New Roman" and run.font.size.pt == 14
                for paragraph in document.paragraphs
                for run in paragraph.runs
            )
        )

        with patch("news.presentation_export.fetch_article_image_url", return_value=""):
            presentation_response = self.client.post(
                reverse("news:selected_short_descriptions_presentation"),
                {},
            )

        self.assertEqual(presentation_response.status_code, 200)
        self.assertEqual(
            presentation_response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
        presentation = PptxPresentation(BytesIO(presentation_response.content))
        self.assertEqual(len(presentation.slides), 5)
        presentation_text = "\n".join(
            shape.text
            for slide in presentation.slides
            for shape in slide.shapes
            if hasattr(shape, "text")
        )
        self.assertIn("Головні події в Україні та світі", presentation_text)
        self.assertIn("Польща", presentation_text)
        self.assertNotIn(selected.title, presentation_text)
        self.assertIn(selected.sentence_summary, presentation_text)
        self.assertNotIn(second_selected.title, presentation_text)
        self.assertNotIn(not_selected.title, presentation_text)
        self.assertNotIn(not_selected.sentence_summary, presentation_text)
        with ZipFile(BytesIO(presentation_response.content)) as archive:
            self.assertTrue(any(name.startswith("ppt/media/") for name in archive.namelist()))

    @patch("news.presentation_export.requests.get")
    @patch("news.presentation_export.validate_public_url")
    @patch("news.presentation_export.fetch_article_image_url")
    def test_selected_short_presentation_embeds_downloaded_key_photo(self, image_url_mock, validate_mock, get_mock):
        image_url = "https://static.gazeta.ua/img2/cache/preview/1256/1256542_w_450.jpg?v=0&g=3"
        image_url_mock.return_value = image_url
        validate_mock.side_effect = lambda value: value

        class FakeImageResponse:
            status_code = 200
            headers = {"Content-Type": "image/jpeg"}
            content = (
                b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,"
                b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
            )

            def close(self):
                return None

        get_mock.return_value = FakeImageResponse()
        UserNews.objects.create(
            **{
                **self.article_data("Title not in presentation"),
                "original_url": "https://example.com/news",
                "country": "Україна",
                "sentence_summary": "Короткий опис для презентації.",
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        self.client.force_login(self.user)

        response = self.client.post(reverse("news:selected_short_descriptions_presentation"), {})

        self.assertEqual(response.status_code, 200)
        image_url_mock.assert_called_once_with("https://example.com/news")
        get_mock.assert_called_once()
        request_kwargs = get_mock.call_args.kwargs
        self.assertIn("User-Agent", request_kwargs["headers"])
        self.assertEqual(request_kwargs["timeout"], (5, 15))
        self.assertTrue(request_kwargs["allow_redirects"])
        presentation = PptxPresentation(BytesIO(response.content))
        text = "\n".join(
            shape.text
            for slide in presentation.slides
            for shape in slide.shapes
            if hasattr(shape, "text")
        )
        self.assertIn("Україна", text)
        self.assertIn("Короткий опис для презентації.", text)
        self.assertNotIn("Title not in presentation", text)
        with ZipFile(BytesIO(response.content)) as archive:
            self.assertTrue(any(name.startswith("ppt/media/") for name in archive.namelist()))

    def test_selected_short_word_day_shift_uses_7_to_16_window(self):
        current_timezone = timezone.get_current_timezone()
        current_moment = timezone.make_aware(
            datetime(2026, 6, 30, 12, 0),
            current_timezone,
        )

        def make_article(title, summary, created_at, *, include=True):
            article = UserNews.objects.create(
                **{
                    **self.article_data(title),
                    "sentence_summary": summary,
                },
                created_by=self.user,
                updated_by=self.user,
                short_output=(
                    UserNews.SHORT_OUTPUT_INCLUDE
                    if include
                    else UserNews.SHORT_OUTPUT_EXCLUDE
                ),
            )
            UserNews.objects.filter(pk=article.pk).update(created_at=created_at)
            return article

        included = make_article(
            "Денна новина",
            "Україна повідомила денну новину.",
            timezone.make_aware(datetime(2026, 6, 30, 8, 0), current_timezone),
        )
        before_window = make_article(
            "Рання новина",
            "Україна повідомила ранню новину.",
            timezone.make_aware(datetime(2026, 6, 30, 6, 59), current_timezone),
        )
        after_window = make_article(
            "Вечірня новина",
            "Україна повідомила вечірню новину.",
            timezone.make_aware(datetime(2026, 6, 30, 16, 2), current_timezone),
        )
        excluded_by_switch = make_article(
            "Невключена денна новина",
            "Україна повідомила невключену денну новину.",
            timezone.make_aware(datetime(2026, 6, 30, 9, 0), current_timezone),
            include=False,
        )
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=current_moment):
            response = self.client.post(reverse("news:selected_short_descriptions_word"), {})

        self.assertEqual(response.status_code, 200)
        document = Document(BytesIO(response.content))
        document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertIn(included.sentence_summary, document_text)
        self.assertNotIn(before_window.sentence_summary, document_text)
        self.assertNotIn(after_window.sentence_summary, document_text)
        self.assertNotIn(excluded_by_switch.sentence_summary, document_text)

    def test_selected_short_word_night_shift_spans_previous_day_after_16(self):
        current_timezone = timezone.get_current_timezone()
        current_moment = timezone.make_aware(
            datetime(2026, 7, 1, 3, 0),
            current_timezone,
        )

        def make_article(title, summary, created_at):
            article = UserNews.objects.create(
                **{
                    **self.article_data(title),
                    "sentence_summary": summary,
                },
                created_by=self.user,
                updated_by=self.user,
                short_output=UserNews.SHORT_OUTPUT_INCLUDE,
            )
            UserNews.objects.filter(pk=article.pk).update(created_at=created_at)
            return article

        before_window = make_article(
            "Попередня денна новина",
            "Україна повідомила попередню денну новину.",
            timezone.make_aware(datetime(2026, 6, 30, 15, 59), current_timezone),
        )
        previous_evening = make_article(
            "Попередня вечірня новина",
            "Україна повідомила попередню вечірню новину.",
            timezone.make_aware(datetime(2026, 6, 30, 16, 2), current_timezone),
        )
        current_morning = make_article(
            "Ранкова нічна новина",
            "Україна повідомила ранкову нічну новину.",
            timezone.make_aware(datetime(2026, 7, 1, 6, 59), current_timezone),
        )
        after_window = make_article(
            "Післянічна новина",
            "Україна повідомила післянічну новину.",
            timezone.make_aware(datetime(2026, 7, 1, 7, 1), current_timezone),
        )
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=current_moment):
            response = self.client.post(reverse("news:selected_short_descriptions_word"), {})

        self.assertEqual(response.status_code, 200)
        document = Document(BytesIO(response.content))
        document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertNotIn(before_window.sentence_summary, document_text)
        self.assertIn(previous_evening.sentence_summary, document_text)
        self.assertIn(current_morning.sentence_summary, document_text)
        self.assertNotIn(after_window.sentence_summary, document_text)

    def test_selected_short_word_after_19_uses_next_day_in_document_date(self):
        current_timezone = timezone.get_current_timezone()
        current_moment = timezone.make_aware(
            datetime(2026, 7, 1, 19, 0),
            current_timezone,
        )
        article = UserNews.objects.create(
            **{
                **self.article_data("Вечірній випуск"),
                "sentence_summary": "Україна повідомила вечірню новину.",
            },
            created_by=self.user,
            updated_by=self.user,
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
        )
        UserNews.objects.filter(pk=article.pk).update(
            created_at=timezone.make_aware(datetime(2026, 7, 1, 19, 5), current_timezone)
        )
        self.client.force_login(self.user)

        with patch("news.views.timezone.now", return_value=current_moment):
            response = self.client.post(reverse("news:selected_short_descriptions_word"), {})

        self.assertEqual(response.status_code, 200)
        document = Document(BytesIO(response.content))
        self.assertEqual(document.paragraphs[1].text, "станом на 02.07.2026")



class LicenseAdminDateRangeTests(TestCase):
    def test_admin_filters_licenses_by_data_po_range(self):
        admin_user = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="SafeTestPassword472!",
        )
        licenss.objects.create(
            guid="old-guid",
            data_po=datetime(2026, 5, 10, 12, 0, tzinfo=datetime_timezone.utc),
            okpo="11111111",
            contragent="Old license",
        )
        licenss.objects.create(
            guid="inside-guid",
            data_po=datetime(2026, 6, 15, 12, 0, tzinfo=datetime_timezone.utc),
            okpo="22222222",
            contragent="Inside license",
        )
        licenss.objects.create(
            guid="future-guid",
            data_po=datetime(2026, 7, 20, 12, 0, tzinfo=datetime_timezone.utc),
            okpo="33333333",
            contragent="Future license",
        )
        self.client.force_login(admin_user)

        response = self.client.get(
            reverse("admin:core_licenss_changelist"),
            {"data_po_from": "2026-06-01", "data_po_to": "2026-06-30"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Inside license")
        self.assertNotContains(response, "Old license")
        self.assertNotContains(response, "Future license")
        self.assertContains(response, 'name="data_po_from"')
        self.assertContains(response, 'value="2026-06-01"')
        self.assertContains(response, 'name="data_po_to"')
        self.assertContains(response, 'value="2026-06-30"')



class LocalLicenseLookupTests(TestCase):
    def test_fetch_license_by_okpo_uses_local_license_without_remote_api(self):
        licenss.objects.create(
            guid="local-okpo-guid",
            data_po=datetime(2026, 8, 1, 12, 0, tzinfo=datetime_timezone.utc),
            okpo="44444444",
            contragent="Local OKPO license",
        )

        with patch("core.license_api.requests.get") as get_mock:
            from core.license_api import fetch_license_by_okpo

            license_data = fetch_license_by_okpo("44444444")

        self.assertEqual(license_data["guid"], "local-okpo-guid")
        self.assertEqual(license_data["contragent"], "Local OKPO license")
        get_mock.assert_not_called()

    def test_fetch_license_by_auth_code_uses_local_license_without_remote_api(self):
        licenss.objects.create(
            guid="12345abcdef67890-local-guid",
            data_po=datetime(2026, 8, 1, 12, 0, tzinfo=datetime_timezone.utc),
            okpo="55555555",
            contragent="Local auth license",
        )

        with patch("core.license_api.requests.get") as get_mock:
            from core.license_api import fetch_license_by_auth_code

            license_data = fetch_license_by_auth_code("abcdef67890")

        self.assertEqual(license_data["guid"], "12345abcdef67890-local-guid")
        self.assertEqual(license_data["contragent"], "Local auth license")
        get_mock.assert_not_called()
