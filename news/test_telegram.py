import asyncio
import json
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from telethon.errors import FloodWaitError
from telethon.tl.types import Channel

from news.models import TelegramChannel, TelegramNewsItem, TelegramScanState, UserNews
from news.telegram import (normalize_channel_url, read_channel, save_channel_items, session_lock,
                           TelegramSetupError, run_telegram_refresh, recover_stale_scan)
from users.models import User


class TelegramParsingTests(SimpleTestCase):
    def test_urls_accept_channels_and_reject_posts_invites_and_foreign_hosts(self):
        self.assertEqual(normalize_channel_url("@RealUkraineReal"), "https://t.me/realukrainereal")
        self.assertEqual(normalize_channel_url("https://t.me/c/12345"), "https://t.me/c/12345")
        for value in ("https://t.me/name/123", "https://t.me/+invite", "https://evil.test/name", "https://t.me/name?q=1"):
            with self.assertRaises(ValueError):
                normalize_channel_url(value)

    def test_session_lock_excludes_other_processes_and_releases(self):
        with tempfile.TemporaryDirectory() as directory, override_settings(TELEGRAM_SESSION_PATH=str(Path(directory)/"news.session")):
            with session_lock():
                with self.assertRaises(TelegramSetupError):
                    with session_lock():
                        pass
            with session_lock():
                pass

    def test_first_scan_cutoff_and_photo_download(self):
        now = timezone.now()
        entity = Channel(id=99, title="News", photo=None, date=now, broadcast=True, username="realukrainereal")
        rows = [SimpleNamespace(id=3, date=now, message="Новий допис", photo=object()),
                SimpleNamespace(id=2, date=now-timedelta(hours=25), message="Старий", photo=None)]
        async def iterator(*args, **kwargs):
            for row in rows:
                yield row
        async def download(message, file):
            file.write(b"test-image")
        client = SimpleNamespace(get_entity=AsyncMock(return_value=entity), iter_messages=iterator, download_media=download)
        channel = SimpleNamespace(channel_url="https://t.me/realukrainereal", channel_id=None, last_message_id=0)
        with patch("news.telegram.save_photo", return_value="telegram_news/test.jpg") as save:
            result = asyncio.run(read_channel(client, channel))
        self.assertEqual(result[1], 3)
        self.assertEqual(len(result[2]), 1)
        self.assertEqual(result[2][0]["photo"], "telegram_news/test.jpg")
        save.assert_called_once()

    def test_incremental_reads_old_to_new_without_skipping_batches(self):
        now = timezone.now()
        entity = Channel(id=99, title="News", photo=None, date=now, broadcast=True, username="realukrainereal")
        arguments = {}
        async def iterator(*args, **kwargs):
            arguments.update(kwargs)
            yield SimpleNamespace(id=11, date=now, message="Новина", photo=None)
        client = SimpleNamespace(get_entity=AsyncMock(return_value=entity), iter_messages=iterator)
        channel = SimpleNamespace(channel_url="https://t.me/realukrainereal", channel_id=None, last_message_id=10)
        result = asyncio.run(read_channel(client, channel))
        self.assertTrue(arguments["reverse"])
        self.assertEqual(arguments["min_id"], 10)
        self.assertEqual(result[1], 11)

    def test_completed_batch_is_saved_before_a_later_network_failure(self):
        now = timezone.now()
        entity = Channel(id=99, title="News", photo=None, date=now, broadcast=True, username="realukrainereal")
        async def iterator(*args, **kwargs):
            for index in range(1,21):
                yield SimpleNamespace(id=index,date=now,message="Новина",photo=None)
            raise ConnectionError("Interrupted")
        client = SimpleNamespace(get_entity=AsyncMock(return_value=entity),iter_messages=iterator)
        channel = SimpleNamespace(channel_url="https://t.me/realukrainereal",channel_id=None,last_message_id=0)
        with patch("news.telegram.save_channel_items") as save:
            with self.assertRaises(ConnectionError):
                asyncio.run(read_channel(client,channel,persist_batches=True))
        save.assert_called_once()
        self.assertEqual(save.call_args.args[1][1],20)
        self.assertEqual(len(save.call_args.args[1][2]),20)


class TelegramJournalTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        media_settings = override_settings(MEDIA_ROOT=directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        default_storage.save("telegram_news/99/1.jpg", ContentFile(b"photo-test-data"))
        self.user = User.objects.create_user(username="telegram-editor", password="TestPassword123!", has_special_rights=True)
        self.user.user_permissions.add(Permission.objects.get(codename="can_use_news_journal", content_type__app_label="news"))
        self.client.force_login(self.user)
        self.channel = TelegramChannel.objects.create(name="Test Channel", channel_url="https://t.me/testchannel")
        self.item = TelegramNewsItem.objects.create(channel=self.channel, message_id=1, title="Україна", text="Повний текст новини",
            link="https://t.me/testchannel/1", published_at=timezone.now(), photo="telegram_news/99/1.jpg")

    def test_channel_crud_and_duplicate_validation(self):
        self.client.post(reverse("news:telegram_channel_create"), {"channel_url":"@AnotherChannel","name":"Ще один"})
        self.assertTrue(TelegramChannel.objects.filter(channel_url="https://t.me/anotherchannel").exists())
        before = TelegramChannel.objects.count()
        self.client.post(reverse("news:telegram_channel_create"), {"channel_url":"https://t.me/AnotherChannel/"})
        self.assertEqual(TelegramChannel.objects.count(), before)
        self.client.post(reverse("news:telegram_channel_toggle", args=[self.channel.pk]))
        self.channel.refresh_from_db()
        self.assertFalse(self.channel.is_active)

    def test_separate_interface_search_photo_and_disabled_channels(self):
        response = self.client.get(reverse("news:telegram_journal"), {"keywords":"УКРАЇНА"})
        self.assertContains(response, "Повний текст новини")
        self.assertContains(response, self.item.photo.url)
        self.channel.is_active = False
        self.channel.save()
        self.assertNotContains(self.client.get(reverse("news:telegram_journal")), "Повний текст новини")

    def test_compact_journal_keeps_complete_text_and_hides_photo_only_posts(self):
        original = "Початок новини.\n\n" + "Усі подробиці події.\n\n" * 45 + "Кінець повного тексту."
        self.item.text = original
        self.item.save(update_fields=["text"])
        for message_id, text in ((2, ""), (3, " \n\t")):
            TelegramNewsItem.objects.create(channel=self.channel, message_id=message_id,
                title="Окреме фото", text=text, link=f"https://t.me/testchannel/{message_id}",
                photo=self.item.photo.name, published_at=timezone.now(), is_selected=True)
        response = self.client.get(reverse("news:telegram_journal"))
        self.assertEqual(response.context["found_count"], 1)
        self.assertEqual(next(c for c in response.context["channels"] if c.pk == self.channel.pk).item_count, 1)
        self.assertNotContains(response, "Окреме фото")
        self.assertContains(response, "Кінець повного тексту.")
        self.assertContains(response, 'class="tg-photo"', count=1)
        displayed = list(response.context["page_obj"])[0].display_text
        self.assertEqual(displayed.split(), original.split())
        self.assertNotIn("\n\n", displayed)
        self.client.post(reverse("news:telegram_transfer_selected"), {"item_ids": [self.item.pk]})
        self.assertEqual(UserNews.objects.get(original_url=self.item.link).paragraph_summary, original)

    def test_transfer_keeps_text_link_and_photo_after_channel_deletion(self):
        url = reverse("news:telegram_transfer_selected")
        self.client.post(url, {"item_ids":[self.item.pk]})
        self.client.post(url, {"item_ids":[self.item.pk]})
        article = UserNews.objects.get(original_url=self.item.link)
        self.assertEqual(article.paragraph_summary, self.item.text)
        self.assertNotEqual(article.source_photo.name, self.item.photo.name)
        self.assertTrue(default_storage.exists(article.source_photo.name))
        response = self.client.post(reverse("news:source_image"), data=json.dumps({"original_url":self.item.link}), content_type="application/json")
        self.assertEqual(response.json()["image_url"], article.source_photo.url)
        self.channel.delete()
        article.refresh_from_db()
        self.assertTrue(article.source_photo)

    def test_save_is_idempotent_and_advances_checkpoint_atomically(self):
        result = (-10099, 3, [dict(message_id=3,title="Новина",text="Текст",link="https://t.me/testchannel/3",photo="",published_at=timezone.now())])
        self.assertEqual(save_channel_items(self.channel,result), 1)
        self.assertEqual(save_channel_items(self.channel,result), 0)
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.last_message_id, 3)
        with patch("news.models.TelegramNewsItem.save", side_effect=RuntimeError("Database failure")):
            broken = (-10099, 4, [dict(message_id=4,title="Новина",text="",link="https://t.me/testchannel/4",photo="",published_at=timezone.now())])
            with self.assertRaises(RuntimeError):
                save_channel_items(self.channel, broken)
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.last_message_id, 3)

    def test_endpoints_require_news_permission_and_post(self):
        self.assertEqual(self.client.get(reverse("news:telegram_channel_toggle", args=[self.channel.pk])).status_code, 405)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(reverse("news:telegram_journal")).status_code,403)


class TelegramWorkerTests(TransactionTestCase):
    def setUp(self):
        TelegramChannel.objects.all().delete()

    def test_failed_channel_does_not_advance_checkpoint_or_stop_other_channels(self):
        with tempfile.TemporaryDirectory() as directory, override_settings(TELEGRAM_SESSION_PATH=str(Path(directory)/"news.session")):
            bad = TelegramChannel.objects.create(name="A", channel_url="https://t.me/badchannel", last_message_id=5)
            good = TelegramChannel.objects.create(name="B", channel_url="https://t.me/goodchannel")
            async def fetch(channel):
                if channel.pk == bad.pk:
                    raise TelegramSetupError("Потрібна авторизація")
                return (-10022,7,[dict(message_id=7,title="Новина",text="Текст",link="https://t.me/goodchannel/7",photo="",published_at=timezone.now())])
            with patch("news.telegram.fetch_channel", side_effect=fetch):
                result = run_telegram_refresh()
            bad.refresh_from_db();good.refresh_from_db()
            self.assertEqual(bad.last_message_id,5)
            self.assertEqual(good.last_message_id,7)
            self.assertEqual(result["added"],1)
            self.assertEqual(result["errors"],1)

    def test_flood_wait_is_respected_for_other_channels(self):
        with tempfile.TemporaryDirectory() as directory, override_settings(TELEGRAM_SESSION_PATH=str(Path(directory)/"news.session")):
            TelegramChannel.objects.create(name="A",channel_url="https://t.me/channelone")
            TelegramChannel.objects.create(name="B",channel_url="https://t.me/channeltwo")
            with patch("news.telegram.fetch_channel", new_callable=AsyncMock,side_effect=FloodWaitError(request=None,capture=3600)) as fetch:
                result = run_telegram_refresh()
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(result["errors"],2)
            self.assertEqual(TelegramChannel.objects.filter(retry_at__gt=timezone.now()).count(),2)

    def test_stale_running_status_recovers(self):
        with tempfile.TemporaryDirectory() as directory, override_settings(TELEGRAM_SESSION_PATH=str(Path(directory)/"news.session")):
            TelegramScanState.objects.create(pk=1,state="running")
            recover_stale_scan()
            self.assertEqual(TelegramScanState.objects.get(pk=1).state,"error")
