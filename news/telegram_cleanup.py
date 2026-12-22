"""Expire Telegram inbox records after 24 hours; keep independent journal photos."""
import hashlib
import logging
from datetime import timedelta
from pathlib import PurePosixPath

from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from news.models import TelegramNewsItem, UserNews

logger = logging.getLogger(__name__)


def copy_journal_photo(name):
    if not name:
        return ""
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    target = "news_source_photos/telegram/" + digest + PurePosixPath(name).suffix
    if default_storage.exists(target):
        return target
    if not default_storage.exists(name):
        raise FileNotFoundError("Фото Telegram відсутнє у сховищі")
    with default_storage.open(name, "rb") as source:
        return default_storage.save(target, source)


def cleanup_telegram_news(now=None):
    threshold = (now or timezone.now()) - timedelta(hours=24)
    ids = list(TelegramNewsItem.objects.filter(created_at__lte=threshold).values_list("pk", flat=True))
    result = {"deleted": 0, "photos_deleted": 0, "errors": 0}
    for pk in ids:
        try:
            with transaction.atomic():
                item = TelegramNewsItem.objects.select_for_update().filter(pk=pk, created_at__lte=threshold).first()
                if item is None:
                    continue
                name = item.photo.name
                if name:
                    # Protect journal entries transferred before independent photo copies were introduced.
                    articles = list(UserNews.objects.select_for_update().filter(source_photo=name))
                    if articles:
                        target = copy_journal_photo(name)
                        UserNews.objects.filter(pk__in=[article.pk for article in articles]).update(source_photo=target)
                    if not TelegramNewsItem.objects.filter(photo=name).exclude(pk=pk).exists():
                        default_storage.delete(name)
                        result["photos_deleted"] += 1
                item.delete()
                result["deleted"] += 1
        except Exception:
            result["errors"] += 1
            logger.exception("Telegram cleanup failed for item %s; will retry", pk)
    return result
