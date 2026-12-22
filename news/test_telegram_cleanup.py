import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings
from django.utils import timezone

from news.models import TelegramChannel, TelegramNewsItem, UserNews
from news.telegram_cleanup import cleanup_telegram_news
from users.models import User


class TelegramCleanupTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.now = timezone.now()
        self.channel = TelegramChannel.objects.create(name="Retention", channel_url="https://t.me/retentionchannel", last_message_id=123, is_active=False)

    def item(self, message_id, age_hours, selected=False, photo=None):
        name = photo or f"telegram_news/123/{message_id}.jpg"
        if not default_storage.exists(name):
            default_storage.save(name, ContentFile(b"original-photo"))
        item = TelegramNewsItem.objects.create(channel=self.channel, message_id=message_id, title="Новина", text="Текст",
            link=f"https://t.me/retentionchannel/{message_id}", photo=name, published_at=self.now-timedelta(days=3), is_selected=selected)
        TelegramNewsItem.objects.filter(pk=item.pk).update(created_at=self.now-timedelta(hours=age_hours))
        return item

    def test_expiration_uses_saved_time_keeps_fresh_and_deletes_selected_and_inactive(self):
        expired = self.item(1,24,selected=True)
        fresh = self.item(2,23)
        result = cleanup_telegram_news(now=self.now)
        self.assertEqual(result,{"deleted":1,"photos_deleted":1,"errors":0})
        self.assertFalse(TelegramNewsItem.objects.filter(pk=expired.pk).exists())
        self.assertFalse(default_storage.exists(expired.photo.name))
        self.assertTrue(TelegramNewsItem.objects.filter(pk=fresh.pk).exists())
        self.assertTrue(default_storage.exists(fresh.photo.name))
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.last_message_id,123)

    def test_legacy_journal_photo_is_copied_before_original_deleted(self):
        item = self.item(1,25)
        user = User.objects.create_user(username="retention-editor")
        article = UserNews.objects.create(title="Журнал",paragraph_summary="Текст",sentence_summary="",original_url=item.link,
            source_photo=item.photo.name,created_by=user,updated_by=user)
        result = cleanup_telegram_news(now=self.now)
        article.refresh_from_db()
        self.assertEqual(result["errors"],0)
        self.assertNotEqual(article.source_photo.name,item.photo.name)
        self.assertFalse(default_storage.exists(item.photo.name))
        with article.source_photo.open("rb") as photo:
            self.assertEqual(photo.read(),b"original-photo")

    def test_shared_photo_is_not_deleted_while_fresh_telegram_item_references_it(self):
        expired = self.item(1,25)
        self.item(2,1,photo=expired.photo.name)
        result = cleanup_telegram_news(now=self.now)
        self.assertEqual(result["deleted"],1)
        self.assertEqual(result["photos_deleted"],0)
        self.assertTrue(default_storage.exists(expired.photo.name))

    def test_storage_failure_keeps_item_for_retry_and_other_items_are_cleaned(self):
        first = self.item(1,25)
        second = self.item(2,25)
        delete = default_storage.delete
        def failing_delete(name):
            if name==first.photo.name:
                raise OSError("Storage unavailable")
            return delete(name)
        with patch("news.telegram_cleanup.default_storage.delete",side_effect=failing_delete), self.assertLogs("news.telegram_cleanup",level="ERROR"):
            result=cleanup_telegram_news(now=self.now)
        self.assertEqual(result["errors"],1)
        self.assertTrue(TelegramNewsItem.objects.filter(pk=first.pk).exists())
        self.assertFalse(TelegramNewsItem.objects.filter(pk=second.pk).exists())
        self.assertEqual(cleanup_telegram_news(now=self.now)["deleted"],1)

    def test_repeated_cleanup_is_idempotent(self):
        self.item(1,25)
        cleanup_telegram_news(now=self.now)
        self.assertEqual(cleanup_telegram_news(now=self.now),{"deleted":0,"photos_deleted":0,"errors":0})
