from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings

from news.services.scheduled_refresh import refresh_scheduled_sources, refresh_rss
from news.views import RSS_AUTO_REFRESH_LAST_KEY, RSS_REFRESH_LOCK_KEY, RSS_REFRESH_STATUS_TTL


@override_settings(NEWS_SOURCES_PARSING_ENABLED=True)
class ScheduledRefreshTests(SimpleTestCase):
    def setUp(self):
        cache.delete_many([RSS_AUTO_REFRESH_LAST_KEY, RSS_REFRESH_LOCK_KEY])

    def tearDown(self):
        cache.delete_many([RSS_AUTO_REFRESH_LAST_KEY, RSS_REFRESH_LOCK_KEY])

    @patch("news.telegram.run_telegram_refresh", return_value={"state": "done", "message": "ok"})
    @patch("news.services.scheduled_refresh.refresh_rss", return_value={"state": "done"})
    def test_separate_sources(self, rss, telegram):
        self.assertEqual(set(refresh_scheduled_sources("rss")), {"rss"})
        telegram.assert_not_called()
        rss.reset_mock()
        self.assertEqual(set(refresh_scheduled_sources("telegram")), {"telegram"})
        rss.assert_not_called()
        telegram.assert_called_once()

    @patch("news.telegram.run_telegram_refresh", return_value={"state": "done"})
    @patch("news.services.scheduled_refresh.refresh_rss", side_effect=RuntimeError("offline"))
    def test_rss_failure_does_not_skip_telegram(self, rss, telegram):
        with self.assertLogs("news.services.scheduled_refresh", level="ERROR"):
            result = refresh_scheduled_sources()
        self.assertEqual(result["rss"]["state"], "error")
        self.assertEqual(result["telegram"]["state"], "done")
        telegram.assert_called_once()

    @override_settings(NEWS_SOURCES_PARSING_ENABLED=False)
    @patch("news.telegram.run_telegram_refresh")
    @patch("news.services.scheduled_refresh.refresh_rss")
    def test_disabled_parsing_is_respected(self, rss, telegram):
        self.assertEqual(refresh_scheduled_sources()["all"]["state"], "disabled")
        rss.assert_not_called()
        telegram.assert_not_called()

    @patch("news.views.run_news_sources_refresh_job")
    def test_existing_lock_skips_rss(self, job):
        cache.add(RSS_REFRESH_LOCK_KEY, {"token": "other"}, RSS_REFRESH_STATUS_TTL)
        self.assertEqual(refresh_rss()["state"], "busy")
        job.assert_not_called()
        self.assertEqual(cache.get(RSS_REFRESH_LOCK_KEY)["token"], "other")

    @patch("news.views.run_news_sources_refresh_job", return_value={"ok": True, "added": 4})
    def test_rss_records_timing_and_releases_lock(self, job):
        def perform(**kwargs):
            self.assertEqual(cache.get(RSS_REFRESH_LOCK_KEY)["token"], kwargs["lock_token"])
            self.assertEqual((kwargs["next_refresh_at"] - kwargs["last_refresh_at"]).total_seconds(), 300)
            return {"ok": True, "added": 4}
        job.side_effect = perform
        with patch("news.views.RSS_AUTO_REFRESH_INTERVAL_SECONDS", 300):
            self.assertEqual(refresh_rss()["added"], 4)
        self.assertIsNotNone(cache.get(RSS_AUTO_REFRESH_LAST_KEY))
        self.assertIsNone(cache.get(RSS_REFRESH_LOCK_KEY))

    @patch("news.views.run_news_sources_refresh_job", side_effect=RuntimeError("unexpected"))
    def test_exception_releases_lock(self, job):
        with self.assertRaises(RuntimeError):
            refresh_rss()
        self.assertIsNone(cache.get(RSS_REFRESH_LOCK_KEY))

    @patch("news.management.commands.refresh_news_sources.refresh_scheduled_sources", return_value={"telegram": {"state": "done"}})
    def test_command_source(self, refresh):
        call_command("refresh_news_sources", source="telegram", stdout=StringIO())
        refresh.assert_called_once_with("telegram")

    @patch("news.management.commands.refresh_news_sources.refresh_scheduled_sources", return_value={"rss": {"state": "error"}})
    def test_command_reports_failure_to_systemd(self, refresh):
        with self.assertRaises(CommandError):
            call_command("refresh_news_sources", source="rss", stdout=StringIO())

    def test_invalid_source(self):
        with self.assertRaises(ValueError):
            refresh_scheduled_sources("invalid")
