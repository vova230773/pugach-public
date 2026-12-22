"""Read-only Telegram ingestion. Authentication is performed by a separate command."""
import asyncio
from contextlib import contextmanager
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import os
import re
from urllib.parse import urlsplit

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import close_old_connections, transaction
from django.utils import timezone

from news.models import TelegramChannel, TelegramNewsItem, TelegramScanState


class TelegramSetupError(Exception):
    pass


def normalize_channel_url(value):
    value = str(value or "").strip()
    if value.startswith("@"):
        value = "https://t.me/" + value[1:]
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != "t.me":
        raise ValueError("Вкажіть адресу https://t.me/назва_каналу або @назва_каналу.")
    path = parsed.path.strip("/")
    # Private channels must already be joined. We never import invite links or join automatically.
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}|c/[0-9]+", path) or parsed.query or parsed.fragment:
        raise ValueError("Вкажіть адресу каналу, а не допису чи запрошення. Для приватного: https://t.me/c/ID.")
    return "https://t.me/" + path.lower()


def session_path():
    path = Path(settings.TELEGRAM_SESSION_PATH).resolve()
    if path.suffix != ".session":
        path = Path(str(path) + ".session")
    return path


@contextmanager
def session_lock():
    """OS lock also protects a session across web and scheduler processes."""
    path = session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(path) + ".lock", "a+b")
    try:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise TelegramSetupError("Telegram-сесія вже використовується. Дочекайтеся завершення читання або входу.") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def make_client():
    from telethon import TelegramClient
    if not settings.TELEGRAM_API_ID or not settings.TELEGRAM_API_HASH:
        raise TelegramSetupError("Налаштуйте TELEGRAM_API_ID та TELEGRAM_API_HASH і виконайте telegram_login.")
    return TelegramClient(str(session_path()), int(settings.TELEGRAM_API_ID), settings.TELEGRAM_API_HASH,
                          receive_updates=False, flood_sleep_threshold=0, request_retries=1, connection_retries=1)


def save_photo(channel_id, message_id, data):
    name = f"telegram_news/{channel_id}/{message_id}.jpg"
    if not default_storage.exists(name):
        name = default_storage.save(name, ContentFile(data))
    return name


async def read_channel(client, channel, persist_batches=False):
    from telethon.tl.types import Channel, PeerChannel
    from telethon.utils import get_peer_id
    path = channel.channel_url.removeprefix("https://t.me/")
    peer = PeerChannel(int(path[2:])) if path.startswith("c/") else path
    entity = await client.get_entity(peer)
    if not isinstance(entity, Channel) or not entity.broadcast:
        raise TelegramSetupError("Адреса має вказувати на Telegram-канал, а не користувача чи групу.")
    channel_id = get_peer_id(entity)
    if channel.channel_id and channel.channel_id != channel_id:
        raise TelegramSetupError("За цією адресою тепер інший канал. Перевірте та змініть адресу джерела.")
    threshold = timezone.now() - timedelta(hours=24)
    rows = []
    last_id = channel.last_message_id
    incremental = bool(last_id)
    async for message in client.iter_messages(entity, min_id=last_id, reverse=True, limit=500,
                                              offset_date=None if incremental else threshold):
        if not incremental and message.date < threshold:
            continue
        last_id = max(last_id, message.id)
        text = (message.message or "").strip()
        if not text and not message.photo:
            continue
        photo_name = ""
        if message.photo:
            # Photo sizes are bounded by Telegram; videos and documents are intentionally excluded.
            buffer = BytesIO()
            await client.download_media(message, file=buffer)
            if not buffer.tell():
                raise TelegramSetupError("Telegram не повернув фото допису. Спробуйте повторне читання.")
            photo_name = await sync_to_async(save_photo)(channel_id, message.id, buffer.getvalue())
        username = entity.username
        base = f"https://t.me/{username}" if username else f"https://t.me/c/{entity.id}"
        rows.append(dict(message_id=message.id, title=(text.splitlines()[0] if text else "Фото")[:500],
                         text=text, link=f"{base}/{message.id}", photo=photo_name, published_at=message.date))
        if persist_batches and len(rows) >= 20:
            await sync_to_async(save_channel_items)(channel, (channel_id, last_id, rows))
            rows = []
    return channel_id, last_id, rows


@transaction.atomic
def save_channel_items(channel, result):
    channel_id, last_id, rows = result
    added = 0
    for row in rows:
        _, created = TelegramNewsItem.objects.get_or_create(channel=channel, message_id=row["message_id"], defaults=row)
        added += int(created)
    channel.channel_id = channel_id
    channel.last_message_id = last_id
    channel.last_fetch_at = timezone.now()
    channel.last_fetch_status = "ok"
    channel.last_fetch_error = ""
    channel.last_scan_new_count = added
    channel.retry_at = None
    channel.save(update_fields=("channel_id", "last_message_id", "last_fetch_at", "last_fetch_status",
                                "last_fetch_error", "last_scan_new_count", "retry_at"))
    return added


async def fetch_channel(channel):
    client = make_client()
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise TelegramSetupError("Потрібна авторизація: виконайте python manage.py telegram_login.")
        # Populate entity cache for private joined channels, without joining anything.
        if "/c/" in channel.channel_url:
            await client.get_dialogs()
        return await read_channel(client, channel, persist_batches=True)
    finally:
        await client.disconnect()


def scan_status():
    state, _ = TelegramScanState.objects.get_or_create(pk=1)
    return {key: getattr(state, key) for key in ("state", "message", "current", "total", "added", "errors")} | {
        "started_at": state.started_at.isoformat() if state.started_at else None,
        "finished_at": state.finished_at.isoformat() if state.finished_at else None,
    }


def recover_stale_scan():
    if TelegramScanState.objects.filter(pk=1, state="running").exists():
        try:
            with session_lock():
                TelegramScanState.objects.filter(pk=1, state="running").update(
                    state="error", message="Попереднє читання перервано. Натисніть «Оновити канали».", finished_at=timezone.now())
        except TelegramSetupError:
            pass


def run_telegram_refresh():
    from telethon.errors import FloodWaitError
    close_old_connections()
    try:
        with session_lock():
            from news.telegram_cleanup import cleanup_telegram_news
            cleanup_telegram_news()
            state, _ = TelegramScanState.objects.get_or_create(pk=1)
            channels = list(TelegramChannel.objects.filter(is_active=True))
            state.state, state.message = "running", "Читання Telegram-каналів…"
            state.current, state.total, state.added, state.errors = 0, len(channels), 0, 0
            state.started_at, state.finished_at = timezone.now(), None
            state.save()
            for index, channel in enumerate(channels, 1):
                state.message = f"Читається канал: {channel.name} ({index}/{len(channels)})"
                state.save(update_fields=("message",))
                channel.refresh_from_db()
                if not channel.is_active:
                    continue
                before_count = channel.news_items.count()
                try:
                    if channel.retry_at and channel.retry_at > timezone.now():
                        raise TelegramSetupError("Telegram обмежив частоту запитів. Повторне читання після " + timezone.localtime(channel.retry_at).strftime("%d.%m %H:%M:%S"))
                    result = asyncio.run(asyncio.wait_for(fetch_channel(channel), timeout=settings.TELEGRAM_FETCH_TIMEOUT_SECONDS))
                    save_channel_items(channel, result)
                except Exception as exc:
                    error = str(exc) if isinstance(exc, TelegramSetupError) else "Не вдалося прочитати канал: " + type(exc).__name__
                    retry_at = channel.retry_at
                    if isinstance(exc, FloodWaitError):
                        retry_at = timezone.now() + timedelta(seconds=exc.seconds)
                        TelegramChannel.objects.filter(is_active=True).update(retry_at=retry_at)
                        error = f"Telegram просить зачекати {exc.seconds} секунд."
                    TelegramChannel.objects.filter(pk=channel.pk).update(last_fetch_at=timezone.now(), last_fetch_status="error",
                        last_fetch_error=error, last_scan_new_count=0, retry_at=retry_at)
                    state.errors += 1
                new_count = max(0, channel.news_items.count() - before_count)
                state.added += new_count
                TelegramChannel.objects.filter(pk=channel.pk).update(last_scan_new_count=new_count)
                state.current = index
                state.save(update_fields=("current", "added", "errors"))
            state.state = "error" if state.errors else "done"
            state.message = f"Читання завершено. Нових: {state.added}. Каналів із помилками: {state.errors}."
            state.finished_at = timezone.now()
            state.save()
            return scan_status()
    except TelegramSetupError as exc:
        return {"state": "busy", "message": str(exc)}
    except Exception as exc:
        message = "Читання перервано: " + type(exc).__name__
        TelegramScanState.objects.filter(pk=1).update(state="error", message=message, finished_at=timezone.now())
        return {"state": "error", "message": message}
    finally:
        close_old_connections()
