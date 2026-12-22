from news.journals import journal_kind, articles_for, route_for, render_journal, copy_to_presentations
from news.forms import PresentationNewsForm
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from xml.etree import ElementTree
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import Case, Count, IntegerField, Max, Q, Value, When
from django.db import close_old_connections, transaction
from django.core.paginator import Paginator
from django.core.validators import URLValidator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST

from news.edit_locks import acquire_card, guard_article_write, lock_message, release_card, LEASE_SECONDS

from news.ai import (
    RSS_AI_SELECTION_LIMIT,
    SyntaxControlError,
    find_duplicate_news,
    generate_news_fields,
    make_final_news_variant,
    rate_news_importance,
    research_event_time,
    run_field_text_action,
    run_syntax_control,
    select_relevant_rss_news,
    translate_rss_title_to_ukrainian,
)
from news.decorators import news_user_required
from news.forms import NewsNoteForm, UserNewsForm
from news.models import RSSKeywordSet, RSSSource, UserNews
from news.models import RSSNewsItem
from news.presentation_export import build_selected_short_descriptions_presentation
from news.rss import (
    PERIOD_CHOICES,
    PERIOD_DELTAS,
    RSS_DEFAULT_KEYWORDS,
    RSS_PAGE_SIZE,
    cache_key_for_source,
    delete_rss_cache_for_sources,
    fetch_source_items,
    rss_refresh_threshold,
    source_payload,
    validate_feed_source,
    validate_public_feed_url,
)
from news.source import SourceFetchError, fetch_article_image_url, fetch_article_text
from news.publika import PUBLIKA_FEED_URL
from news.ukrnet import UKRNET_FEED_URL
from news.word_export import (
    build_news_document,
    build_news_journal_document,
    build_selected_short_descriptions_document,
    primary_country_for_text,
)


logger = logging.getLogger(__name__)

RSS_CLEANUP_THROTTLE_KEY = "news:rss:cleanup:24h"
RSS_CLEANUP_THROTTLE_SECONDS = int(getattr(settings, "NEWS_RSS_CLEANUP_THROTTLE_SECONDS", 300))
RSS_AUTO_CLEANUP_HOURS = int(getattr(settings, "NEWS_RSS_AUTO_CLEANUP_HOURS", 24))
RSS_AUTO_REFRESH_INTERVAL_SECONDS = int(getattr(settings, "NEWS_RSS_AUTO_REFRESH_INTERVAL_SECONDS", 600))
RSS_AUTO_REFRESH_LAST_KEY = "news:rss:auto:last-refresh-at"
RSS_REFRESH_LOCK_KEY = "news:rss:refresh:lock"
RSS_REFRESH_LOCK_TTL = int(getattr(settings, "NEWS_RSS_REFRESH_LOCK_TTL", 6 * 60 * 60))
RSS_REFRESH_STATUS_KEY = "news:rss:refresh:status"
RSS_REFRESH_STATUS_TTL = int(getattr(settings, "NEWS_RSS_REFRESH_STATUS_TTL", 3600))
RSS_TRANSLATE_BATCH_SIZE = int(getattr(settings, "NEWS_RSS_TRANSLATE_BATCH_SIZE", 100))
RSS_TRANSLATE_LOCK_KEY = "news:rss:translate:running"
RSS_TRANSLATE_STATUS_KEY = "news:rss:translate:status"
RSS_TRANSLATE_STATUS_TTL = int(getattr(settings, "NEWS_RSS_TRANSLATE_STATUS_TTL", 3600))
RSS_UNDO_SESSION_KEY = "news_rss_last_undo"


def parse_rss_keywords(value):
    return [keyword.strip() for keyword in str(value or "").split(",") if keyword.strip()]


def set_rss_undo(request, payload):
    request.session[RSS_UNDO_SESSION_KEY] = payload
    request.session.modified = True


def rss_item_snapshot(item):
    return {
        "item_uid": item.item_uid,
        "source_id": item.source_id,
        "title": item.title,
        "description": item.description,
        "search_text": item.search_text,
        "link": item.link,
        "original_source_name": item.original_source_name,
        "image_url": item.image_url,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "is_selected": item.is_selected,
    }


def rss_keyword_set_payload(keyword_set):
    return {
        "id": keyword_set.pk,
        "name": keyword_set.name,
        "keywords": keyword_set.keywords,
        "is_default": keyword_set.is_default,
    }


def cleanup_duplicate_rss_items_by_title_prefix(prefix_length=50, source_ids=None):
    seen_title_prefixes = set()
    duplicate_ids = []
    queryset = RSSNewsItem.objects.exclude(title="").order_by("id")
    if source_ids is not None:
        queryset = queryset.filter(source_id__in=source_ids)
    for item in queryset.values("id", "title").iterator():
        normalized_prefix = str(item["title"] or "").strip()[:prefix_length].casefold()
        if not normalized_prefix:
            continue
        if normalized_prefix in seen_title_prefixes:
            duplicate_ids.append(item["id"])
        else:
            seen_title_prefixes.add(normalized_prefix)
    if not duplicate_ids:
        return 0, []

    deleted_count, _details = RSSNewsItem.objects.filter(id__in=duplicate_ids).delete()
    delete_rss_cache_for_sources()
    return deleted_count, duplicate_ids


def rss_refresh_status_payload(state="idle", message="", **extra):
    current = int(extra.get("current") or 0)
    total = int(extra.get("total") or 0)
    if total > 0 and "progress_percent" not in extra:
        extra["progress_percent"] = min(100, max(0, round((current / total) * 100)))
    if total > 0 and "remaining" not in extra:
        extra["remaining"] = max(0, total - current)
    payload = {
        "state": state,
        "message": message,
        "updated_at": timezone.now().isoformat(),
    }
    payload.update(extra)
    return payload


def parse_cached_datetime(value):
    if not value:
        return None
    parsed = parse_datetime(str(value))
    if not parsed:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def refresh_next_time(started_at):
    return started_at + timedelta(seconds=RSS_AUTO_REFRESH_INTERVAL_SECONDS)


def enrich_auto_refresh_timing(status):
    payload = dict(status or {})
    now = timezone.now()
    last_refresh_at = parse_cached_datetime(payload.get("last_refresh_at") or cache.get(RSS_AUTO_REFRESH_LAST_KEY))
    next_refresh_at = parse_cached_datetime(payload.get("next_refresh_at"))
    if not next_refresh_at and last_refresh_at:
        next_refresh_at = refresh_next_time(last_refresh_at)

    payload["auto_refresh_interval_seconds"] = RSS_AUTO_REFRESH_INTERVAL_SECONDS
    if last_refresh_at:
        payload["last_refresh_at"] = last_refresh_at.isoformat()
    if next_refresh_at:
        payload["next_refresh_at"] = next_refresh_at.isoformat()
        payload["seconds_to_next_refresh"] = max(0, int((next_refresh_at - now).total_seconds()))
    else:
        payload["seconds_to_next_refresh"] = 0
    return payload


def format_scan_datetime(value):
    if not value:
        return "ще не було"
    return timezone.localtime(value).strftime("%d.%m.%Y %H:%M")


def rss_scan_summary(status=None):
    payload = dict(status or {})
    item_count = RSSNewsItem.objects.count()
    selected_count = RSSNewsItem.objects.filter(is_selected=True).count()
    last_source_fetch_at = RSSSource.objects.aggregate(value=Max("last_fetch_at")).get("value")
    last_refresh_at = parse_cached_datetime(payload.get("last_refresh_at"))
    last_scan_at = last_source_fetch_at or last_refresh_at
    if last_refresh_at and (not last_scan_at or last_refresh_at > last_scan_at):
        last_scan_at = last_refresh_at

    added = payload.get("added", payload.get("loaded", 0))
    old_deleted = payload.get("old_deleted", 0)
    return {
        "item_count": item_count,
        "selected_count": selected_count,
        "unselected_count": max(0, item_count - selected_count),
        "last_scan_at": last_scan_at,
        "last_scan_at_iso": last_scan_at.isoformat() if last_scan_at else "",
        "last_scan_display": format_scan_datetime(last_scan_at),
        "state": payload.get("state") or "idle",
        "message": payload.get("message") or "",
        "added": int(added or 0),
        "old_deleted": int(old_deleted or 0),
    }


def add_scan_summary_to_status(status):
    payload = enrich_auto_refresh_timing(status)
    payload["scan_summary"] = rss_scan_summary(payload)
    payload["source_counts"] = rss_source_item_counts()
    return payload


def rss_source_item_counts():
    return dict(
        RSSSource.objects.annotate(item_count=Count("news_items"))
        .values_list("pk", "item_count")
    )


def touch_rss_refresh_lock():
    try:
        cache.touch(RSS_REFRESH_LOCK_KEY, RSS_REFRESH_LOCK_TTL)
    except Exception:
        logger.exception("Failed to refresh RSS lock TTL")


def release_rss_refresh_lock(lock_token):
    if not lock_token:
        return
    lock_payload = cache.get(RSS_REFRESH_LOCK_KEY) or {}
    if lock_payload.get("token") == lock_token:
        cache.delete(RSS_REFRESH_LOCK_KEY)


def existing_rss_refresh_status():
    status = cache.get(RSS_REFRESH_STATUS_KEY) or {}
    if status.get("state") == "running":
        return status
    return rss_refresh_status_payload(
        "running",
        "Оновлення RSS вже виконується.",
        current=0,
        total=1,
        remaining=1,
        phase="locked",
        rss_current=0,
        rss_total=0,
    )


def recalculate_rss_source_scan_counts(source_ids=None):
    sources = RSSSource.objects.all()
    if source_ids is not None:
        sources = sources.filter(pk__in=source_ids)
    resolved_source_ids = list(sources.values_list("pk", flat=True))
    if not resolved_source_ids:
        return {}

    counts = dict(
        RSSNewsItem.objects.filter(source_id__in=resolved_source_ids)
        .values_list("source_id")
        .annotate(item_count=Count("id"))
        .values_list("source_id", "item_count")
    )
    for source_id in resolved_source_ids:
        counts.setdefault(source_id, 0)
    for source_id, item_count in counts.items():
        RSSSource.objects.filter(pk=source_id).update(last_scan_new_count=item_count)
    return counts


def reset_rss_source_scan_counts(source_ids=None):
    sources = RSSSource.objects.all()
    if source_ids is not None:
        sources = sources.filter(pk__in=source_ids)
    source_ids = list(sources.values_list("pk", flat=True))
    if source_ids:
        RSSSource.objects.filter(pk__in=source_ids).update(last_scan_new_count=0)
    return {source_id: 0 for source_id in source_ids}


def update_rss_source_scan_counts(source_counts, source_ids=None):
    if source_ids is None:
        resolved_source_ids = list(RSSSource.objects.values_list("pk", flat=True))
    else:
        resolved_source_ids = list(source_ids)
    normalized_counts = {int(source_id): int(source_counts.get(source_id, 0)) for source_id in resolved_source_ids}
    for source_id, item_count in normalized_counts.items():
        RSSSource.objects.filter(pk=source_id).update(last_scan_new_count=item_count)
    return normalized_counts


def cleanup_old_unselected_rss_items(hours=RSS_AUTO_CLEANUP_HOURS):
    threshold = timezone.now() - timedelta(hours=hours)
    queryset = RSSNewsItem.objects.filter(is_selected=False).filter(
        Q(published_at__lt=threshold) | Q(published_at__isnull=True, created_at__lt=threshold)
    )
    source_ids = list(queryset.values_list("source_id", flat=True).distinct())
    if not source_ids:
        return 0
    deleted_count, _details = queryset.delete()
    delete_rss_cache_for_sources(source_ids)
    return deleted_count


def split_special_refresh_sources(sources):
    rss_sources = [
        source
        for source in sources
        if source.feed_url not in {UKRNET_FEED_URL, PUBLIKA_FEED_URL}
    ]
    # UKR.NET and publika.ua are intentionally excluded from every refresh.
    return rss_sources, False, False


def split_ukrnet_refresh_sources(sources):
    rss_sources, include_ukrnet, _include_publika = split_special_refresh_sources(sources)
    return rss_sources, include_ukrnet


def estimated_refresh_total_units(source_ids=None, include_ukrnet=True):
    sources_queryset = RSSSource.objects.filter(is_active=True)
    if source_ids is not None:
        sources_queryset = sources_queryset.filter(pk__in=source_ids)
    sources = list(sources_queryset.only("id", "feed_url"))
    rss_sources, _include_ukrnet, _include_publika = split_special_refresh_sources(sources)
    return 1 + len(rss_sources)


def run_news_sources_refresh_job(
    source_ids=None,
    include_ukrnet=True,
    lock_token=None,
    last_refresh_at=None,
    next_refresh_at=None,
):
    close_old_connections()
    if last_refresh_at is None:
        last_refresh_at = timezone.now()
    if next_refresh_at is None:
        next_refresh_at = refresh_next_time(last_refresh_at)
    progress = {
        "current": 0,
        "total": 1,
        "rss_current": 0,
        "rss_total": 0,
    }
    try:
        sources_queryset = RSSSource.objects.filter(is_active=True)
        if source_ids is not None:
            sources_queryset = sources_queryset.filter(pk__in=source_ids)
        sources = list(sources_queryset.order_by("sort_order", "name", "id"))
        rss_sources, _include_ukrnet, _include_publika = split_special_refresh_sources(sources)
        rss_source_ids = [source.pk for source in rss_sources]
        total_units = len(rss_sources) + 1
        progress.update(
            current=0,
            total=max(total_units, 1),
            rss_current=0,
            rss_total=len(rss_sources),
        )

        def set_refresh_progress(message, *, current=None, total=None, source=None, phase="", rss_current=None):
            if total is not None:
                progress["total"] = max(int(total), 1)
            if current is not None:
                progress["current"] = min(max(int(current), 0), progress["total"])
            if rss_current is not None:
                progress["rss_current"] = int(rss_current)
            payload = {
                "current": progress["current"],
                "total": progress["total"],
                "remaining": max(0, progress["total"] - progress["current"]),
                "phase": phase,
                "rss_current": progress["rss_current"],
                "rss_total": progress["rss_total"],
            }
            if source:
                payload.update(source_id=source.pk, source_name=source.name)
            touch_rss_refresh_lock()
            cache.set(
                RSS_REFRESH_STATUS_KEY,
                rss_refresh_status_payload("running", message, **payload),
                RSS_REFRESH_STATUS_TTL,
            )

        reset_rss_source_scan_counts(rss_source_ids)
        new_source_counts = {source_id: 0 for source_id in rss_source_ids}
        loaded_count = 0
        for index, source in enumerate(rss_sources, start=1):
            set_refresh_progress(
                f"Читається RSS-стрічка: {source.name} ({index} із {len(rss_sources)})",
                source=source,
                phase="rss",
                rss_current=index - 1,
            )
            before_count = RSSNewsItem.objects.filter(source=source).count()
            fetch_source_items(source, force_refresh=True, min_published_at=rss_refresh_threshold())
            after_count = RSSNewsItem.objects.filter(source=source).count()
            new_count = max(after_count - before_count, 0)
            new_source_counts[source.pk] = new_count
            loaded_count += new_count
            set_refresh_progress(
                f"Прочитано RSS-стрічку: {source.name} ({index} із {len(rss_sources)})",
                current=progress["current"] + 1,
                source=source,
                phase="rss",
                rss_current=index,
            )

        source_counts = update_rss_source_scan_counts(new_source_counts, rss_source_ids)
        set_refresh_progress("Видаляються старі невідмічені новини...", current=progress["current"], phase="cleanup")
        old_deleted_count = cleanup_old_unselected_rss_items()
        final_count = RSSNewsItem.objects.count()
        progress["current"] = progress["total"]
        message = (
            f"Новини оновлено. Додано нових: {loaded_count}. "
            f"Видалено старих невідмічених: {old_deleted_count}. У базі: {final_count}."
        )
        cache.set(
            RSS_REFRESH_STATUS_KEY,
            rss_refresh_status_payload(
                "done",
                message,
                added=loaded_count,
                loaded=loaded_count,
                duplicates_deleted=0,
                old_deleted=old_deleted_count,
                removed_before_refresh=0,
                current=progress["total"],
                total=progress["total"],
                remaining=0,
                progress_percent=100,
                rss_current=progress["rss_total"],
                rss_total=progress["rss_total"],
                source_counts=source_counts,
                last_refresh_at=last_refresh_at.isoformat() if last_refresh_at else "",
                next_refresh_at=next_refresh_at.isoformat() if next_refresh_at else "",
            ),
            RSS_REFRESH_STATUS_TTL,
        )
        return {
            "ok": True,
            "added": loaded_count,
            "old_deleted": old_deleted_count,
            "source_counts": source_counts,
            "final_count": final_count,
        }
    except Exception:
        logger.exception("Failed to refresh news sources in background")
        cache.set(
            RSS_REFRESH_STATUS_KEY,
            rss_refresh_status_payload(
                "error",
                "Оновлення новин завершилось з помилкою.",
                current=progress["current"],
                total=progress["total"],
                remaining=max(0, progress["total"] - progress["current"]),
                phase="error",
                rss_current=progress["rss_current"],
                rss_total=progress["rss_total"],
                last_refresh_at=last_refresh_at.isoformat() if last_refresh_at else "",
                next_refresh_at=next_refresh_at.isoformat() if next_refresh_at else "",
            ),
            RSS_REFRESH_STATUS_TTL,
        )
        return {"ok": False, "added": 0, "old_deleted": 0, "source_counts": {}}
    finally:
        release_rss_refresh_lock(lock_token)
        close_old_connections()


def run_rss_refresh_job(source_ids, lock_token=None):
    return run_news_sources_refresh_job(source_ids=source_ids, include_ukrnet=False, lock_token=lock_token)


def start_news_sources_refresh(force=False, message=None):
    now = timezone.now()
    previous_started_at = parse_cached_datetime(cache.get(RSS_AUTO_REFRESH_LAST_KEY))
    if not force and previous_started_at and now < refresh_next_time(previous_started_at):
        status = cache.get(RSS_REFRESH_STATUS_KEY) or rss_refresh_status_payload(
            "idle",
            "Наступний автоматичний парсинг ще не настав.",
        )
        return False, add_scan_summary_to_status(status)

    lock_token = uuid.uuid4().hex
    lock_payload = {
        "token": lock_token,
        "type": "manual" if force else "auto",
        "started_at": now.isoformat(),
    }
    if not cache.add(RSS_REFRESH_LOCK_KEY, lock_payload, RSS_REFRESH_LOCK_TTL):
        return False, add_scan_summary_to_status(existing_rss_refresh_status())

    next_refresh_at = refresh_next_time(now)
    total_units = estimated_refresh_total_units(include_ukrnet=True)
    rss_total = len(
        split_ukrnet_refresh_sources(RSSSource.objects.filter(is_active=True).only("id", "feed_url"))[0]
    )
    cache.set(RSS_AUTO_REFRESH_LAST_KEY, now.isoformat(), RSS_REFRESH_STATUS_TTL)
    status = rss_refresh_status_payload(
        "running",
        message or ("Ручне сканування новин запущено." if force else "Автоматичний парсинг новин запущено."),
        current=0,
        total=total_units,
        remaining=total_units,
        phase="start",
        rss_current=0,
        rss_total=rss_total,
        last_refresh_at=now.isoformat(),
        next_refresh_at=next_refresh_at.isoformat(),
    )
    cache.set(RSS_REFRESH_STATUS_KEY, status, RSS_REFRESH_STATUS_TTL)
    thread = threading.Thread(
        target=run_news_sources_refresh_job,
        kwargs={
            "include_ukrnet": True,
            "lock_token": lock_token,
            "last_refresh_at": now,
            "next_refresh_at": next_refresh_at,
        },
        daemon=True,
    )
    thread.start()
    return True, add_scan_summary_to_status(status)


def start_rss_refresh(source_ids):
    source_ids = list(source_ids)
    lock_token = uuid.uuid4().hex
    lock_payload = {
        "token": lock_token,
        "type": "rss",
        "started_at": timezone.now().isoformat(),
    }
    if not cache.add(RSS_REFRESH_LOCK_KEY, lock_payload, RSS_REFRESH_LOCK_TTL):
        return False, existing_rss_refresh_status()
    total_units = estimated_refresh_total_units(source_ids, include_ukrnet=False)
    sources = RSSSource.objects.filter(pk__in=source_ids, is_active=True).only("id", "feed_url")
    rss_sources, _include_ukrnet = split_ukrnet_refresh_sources(sources)
    status = rss_refresh_status_payload(
        "running",
        "RSS-оновлення запущено. Новини завантажуються у фоні.",
        current=0,
        total=total_units,
        remaining=total_units,
        phase="start",
        rss_current=0,
        rss_total=len(rss_sources),
    )
    cache.set(RSS_REFRESH_STATUS_KEY, status, RSS_REFRESH_STATUS_TTL)
    thread = threading.Thread(target=run_rss_refresh_job, args=(source_ids, lock_token), daemon=True)
    thread.start()
    return True, status


def is_probably_ukrainian_title(title):
    text = str(title or "").strip().casefold()
    if not text:
        return True
    if re.search(r"[ыэёъ]", text):
        return False
    if re.search(r"[іїєґ]", text):
        return True
    ukrainian_words = (
        "є",
        "що",
        "цей",
        "ці",
        "цього",
        "україна",
        "україни",
        "україн",
        "після",
        "під",
        "від",
        "для",
        "або",
        "його",
        "її",
    )
    return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) for word in ukrainian_words)


def rss_translate_status_payload(state="idle", message="", **extra):
    payload = {
        "state": state,
        "message": message,
        "updated_at": timezone.now().isoformat(),
        "total": 0,
        "processed": 0,
        "translated": 0,
        "skipped": 0,
        "errors": 0,
    }
    payload.update(extra)
    return payload


def translate_saved_rss_titles(item_ids=None, batch_size=RSS_TRANSLATE_BATCH_SIZE, progress_callback=None):
    translated = 0
    skipped = 0
    errors = 0
    processed = 0
    queryset = RSSNewsItem.objects.exclude(title="").order_by("id").only("id", "title")
    if item_ids is not None:
        queryset = queryset.filter(pk__in=item_ids)
    total = queryset.count()
    for item in queryset.iterator(chunk_size=100):
        if processed >= batch_size:
            break
        processed += 1
        if is_probably_ukrainian_title(item.title):
            skipped += 1
            if progress_callback:
                progress_callback(processed, total, translated, skipped, errors)
            continue
        try:
            translated_title = translate_rss_title_to_ukrainian(item.title)
            if translated_title and translated_title != item.title:
                item.title = translated_title[:500]
                item.save(update_fields=("title", "search_text", "updated_at"))
                translated += 1
            else:
                skipped += 1
        except Exception:
            errors += 1
            logger.exception("Failed to translate RSS title", extra={"rss_item_id": item.pk})
        if progress_callback:
            progress_callback(processed, total, translated, skipped, errors)
    return {
        "translated": translated,
        "skipped": skipped,
        "errors": errors,
        "processed": processed,
        "batch_size": batch_size,
        "total": total,
    }


def run_rss_translate_job(item_ids):
    close_old_connections()
    item_ids = list(dict.fromkeys(item_ids))
    batch_size = max(len(item_ids), 1)

    def update_progress(processed, total, translated, skipped, errors):
        cache.set(
            RSS_TRANSLATE_STATUS_KEY,
            rss_translate_status_payload(
                "running",
                f"Перекладаємо заголовки: {processed}/{total}.",
                total=total,
                processed=processed,
                translated=translated,
                skipped=skipped,
                errors=errors,
            ),
            RSS_TRANSLATE_STATUS_TTL,
        )

    try:
        cache.set(
            RSS_TRANSLATE_STATUS_KEY,
            rss_translate_status_payload(
                "running",
                "Переклад заголовків запущено.",
                total=len(item_ids),
            ),
            RSS_TRANSLATE_STATUS_TTL,
        )
        result = translate_saved_rss_titles(
            item_ids=item_ids,
            batch_size=batch_size,
            progress_callback=update_progress,
        )
        message = (
            f"Перекладено заголовків: {result['translated']}. "
            f"Пропущено: {result['skipped']}. Помилок: {result['errors']}."
        )
        cache.set(
            RSS_TRANSLATE_STATUS_KEY,
            rss_translate_status_payload("done", message, **result),
            RSS_TRANSLATE_STATUS_TTL,
        )
    except Exception:
        logger.exception("Failed to translate RSS titles in background")
        cache.set(
            RSS_TRANSLATE_STATUS_KEY,
            rss_translate_status_payload("error", "Переклад заголовків завершився з помилкою."),
            RSS_TRANSLATE_STATUS_TTL,
        )
    finally:
        cache.delete(RSS_TRANSLATE_LOCK_KEY)
        close_old_connections()


def start_rss_translate(item_ids):
    item_ids = [int(item_id) for item_id in item_ids if str(item_id).isdigit()]
    if not item_ids:
        return False, rss_translate_status_payload("idle", "На сторінці немає новин для перекладу.")
    if not cache.add(RSS_TRANSLATE_LOCK_KEY, "1", RSS_TRANSLATE_STATUS_TTL):
        status = cache.get(RSS_TRANSLATE_STATUS_KEY) or rss_translate_status_payload(
            "running",
            "Переклад заголовків уже виконується.",
        )
        return False, status
    status = rss_translate_status_payload(
        "running",
        "Переклад заголовків запущено.",
        total=len(item_ids),
    )
    cache.set(RSS_TRANSLATE_STATUS_KEY, status, RSS_TRANSLATE_STATUS_TTL)
    thread = threading.Thread(target=run_rss_translate_job, args=(item_ids,), daemon=True)
    thread.start()
    return True, status


def save_user_news_article(article, user, created=False):
    if created:
        article.created_by = user
    article.updated_by = user
    article.save()
    return article


def filtered_journal_articles(search_query="", selected_date=None, kind=UserNews.MAIN):
    articles = UserNews.objects.filter(journal_kind=kind).select_related(
        "created_by", "updated_by", "locked_by"
    )
    if search_query:
        articles = articles.filter(
            Q(title__icontains=search_query)
            | Q(country__icontains=search_query)
            | Q(event_time__icontains=search_query)
            | Q(sentence_summary__icontains=search_query)
            | Q(paragraph_summary__icontains=search_query)
            | Q(original_url__icontains=search_query)
            | Q(created_by__username__icontains=search_query)
            | Q(created_by__first_name__icontains=search_query)
            | Q(created_by__last_name__icontains=search_query)
        ).distinct()
    if selected_date:
        articles = articles.filter(created_at__date=selected_date)
    return articles.order_by("sort_order", "-created_at", "-id")


@news_user_required
def rss_journal(request):
    sources = list(
        RSSSource.objects.annotate(item_count=Count("news_items"))
        .order_by("sort_order", "name", "id")
    )
    keyword_sets = list(RSSKeywordSet.objects.order_by("name", "id"))
    default_keyword_set = next((item for item in keyword_sets if item.is_default), None)
    active_sources = [source for source in sources if source.is_active]
    selected_source_id = request.GET.get("source", "").strip()
    selected_source = None
    selected_sources = active_sources
    if selected_source_id:
        selected_source = next((source for source in sources if str(source.pk) == selected_source_id), None)
        selected_sources = [selected_source] if selected_source and selected_source.is_active else []

    period_values = {value for value, _label in PERIOD_CHOICES}
    selected_period = request.GET.get("period", "all")
    if selected_period not in period_values:
        selected_period = "all"

    force_refresh = request.GET.get("refresh") == "1"
    if force_refresh:
        started, status = start_news_sources_refresh(force=True)
        messages.info(request, status["message"])

    queryset = RSSNewsItem.objects.select_related("source").filter(
        source__in=selected_sources,
        source__is_active=True,
    )
    period_delta = PERIOD_DELTAS.get(selected_period)
    if period_delta:
        queryset = queryset.filter(published_at__gte=timezone.now() - period_delta)

    fallback_keywords = ", ".join(RSS_DEFAULT_KEYWORDS)
    default_keywords = default_keyword_set.keywords if default_keyword_set else fallback_keywords
    keywords_value = request.GET.get("keywords", default_keywords)
    selected_keyword_set_id = request.GET.get("keyword_set", "").strip()
    if not selected_keyword_set_id and request.GET.get("keywords") is None and default_keyword_set:
        selected_keyword_set_id = str(default_keyword_set.pk)
    keywords = parse_rss_keywords(keywords_value)
    if request.GET.get("keywords") is not None and keywords:
        keyword_query = Q()
        for keyword in keywords:
            keyword_query |= Q(search_text__contains=keyword.casefold())
        queryset = queryset.filter(Q(is_selected=True) | keyword_query)

    queryset = queryset.order_by("-is_selected", "-published_at", "-id")

    found_count = queryset.count()
    paginator = Paginator(queryset, RSS_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)
    query_params.pop("refresh", None)
    page_query = query_params.urlencode()
    source_query_params = query_params.copy()
    source_query_params.pop("source", None)
    source_query = source_query_params.urlencode()
    selected_sort_query_params = query_params.copy()
    selected_sort_query_params["sort"] = "selected"
    selected_sort_query = selected_sort_query_params.urlencode()
    refresh_status = add_scan_summary_to_status(
        cache.get(RSS_REFRESH_STATUS_KEY) or rss_refresh_status_payload("idle", "")
    )

    return render(
        request,
        "news/rss_journal.html",
        {
            "sources": sources,
            "selected_source": selected_source,
            "selected_source_id": selected_source_id,
            "selected_period": selected_period,
            "period_choices": PERIOD_CHOICES,
            "page_obj": page_obj,
            "items": page_obj.object_list,
            "page_query": page_query,
            "source_query": source_query,
            "selected_sort_query": selected_sort_query,
            "keywords_value": keywords_value,
            "found_count": found_count,
            "rss_page_size": RSS_PAGE_SIZE,
            "keyword_sets": keyword_sets,
            "selected_keyword_set_id": selected_keyword_set_id,
            "rss_refresh_status": refresh_status,
            "rss_scan_summary": refresh_status["scan_summary"],
            "title": "RSS-новини",
        },
    )


def rss_error(message, status=400):
    return JsonResponse({"ok": False, "error": message}, status=status)


@news_user_required
@require_POST
def rss_keyword_set_create(request):
    name = str(request.POST.get("name", "")).strip()
    keywords = str(request.POST.get("keywords", "")).strip()
    is_default = str(request.POST.get("is_default", "")).lower() in {"1", "true", "on", "yes"}
    if not name:
        return rss_error("Вкажіть назву набору.")
    if not keywords:
        return rss_error("Вкажіть ключові слова.")
    keyword_set = RSSKeywordSet.objects.create(
        name=name,
        keywords=keywords,
        is_default=is_default,
        created_by=request.user,
    )
    return JsonResponse({"ok": True, "keyword_set": rss_keyword_set_payload(keyword_set)})


@news_user_required
@require_POST
def rss_keyword_set_update(request, pk):
    keyword_set = get_object_or_404(RSSKeywordSet, pk=pk)
    name = str(request.POST.get("name", keyword_set.name)).strip()
    keywords = str(request.POST.get("keywords", "")).strip()
    is_default = str(request.POST.get("is_default", "")).lower() in {"1", "true", "on", "yes"}
    if not name:
        return rss_error("Вкажіть назву набору.")
    if not keywords:
        return rss_error("Вкажіть ключові слова.")
    keyword_set.name = name
    keyword_set.keywords = keywords
    keyword_set.is_default = is_default
    keyword_set.save(update_fields=("name", "keywords", "is_default", "updated_at"))
    return JsonResponse({"ok": True, "keyword_set": rss_keyword_set_payload(keyword_set)})


@news_user_required
@require_POST
def rss_keyword_set_delete(request, pk):
    keyword_set = get_object_or_404(RSSKeywordSet, pk=pk)
    deleted_default = keyword_set.is_default
    keyword_set.delete()
    if deleted_default:
        replacement = RSSKeywordSet.objects.order_by("name", "id").first()
        if replacement:
            replacement.is_default = True
            replacement.save(update_fields=("is_default", "updated_at"))
    return JsonResponse({"ok": True})


def normalize_rss_url(value):
    return str(value or "").strip()


@news_user_required
@require_POST
def rss_source_create(request):
    feed_url = normalize_rss_url(request.POST.get("feed_url"))
    name = str(request.POST.get("name") or "").strip()
    site_url = normalize_rss_url(request.POST.get("site_url"))
    if not feed_url:
        return rss_error("Вкажіть RSS URL.")
    if RSSSource.objects.filter(feed_url=feed_url).exists():
        return rss_error("Таке RSS-джерело вже існує.")
    try:
        detected_name, detected_site_url = validate_feed_source(feed_url)
    except ValueError as exc:
        return rss_error(str(exc))
    except Exception:
        logger.exception("Failed to validate RSS source", extra={"feed_url": feed_url})
        return rss_error("Не вдалося прочитати RSS/Atom стрічку.")
    source = RSSSource.objects.create(
        name=name or detected_name or feed_url,
        feed_url=feed_url,
        site_url=site_url or detected_site_url,
        is_active=True,
    )
    return JsonResponse({"ok": True, "source": source_payload(source)})


@news_user_required
@require_POST
def rss_source_update(request, pk):
    source = get_object_or_404(RSSSource, pk=pk)
    old_cache_key = cache_key_for_source(source)
    feed_url = normalize_rss_url(request.POST.get("feed_url"))
    name = str(request.POST.get("name") or "").strip()
    site_url = normalize_rss_url(request.POST.get("site_url"))
    if not feed_url:
        return rss_error("Вкажіть RSS URL.")
    if RSSSource.objects.filter(feed_url=feed_url).exclude(pk=source.pk).exists():
        return rss_error("Таке RSS-джерело вже існує.")
    detected_name = ""
    detected_site_url = ""
    feed_url_changed = feed_url != source.feed_url
    if feed_url_changed:
        try:
            detected_name, detected_site_url = validate_feed_source(feed_url)
        except ValueError as exc:
            return rss_error(str(exc))
        except Exception:
            logger.exception("Failed to validate RSS source", extra={"feed_url": feed_url})
            return rss_error("Не вдалося прочитати RSS/Atom стрічку.")
    source.name = name or detected_name or source.name or feed_url
    source.feed_url = feed_url
    source.site_url = site_url or detected_site_url
    source.save()
    if feed_url_changed:
        cache.delete(old_cache_key)
    return JsonResponse({"ok": True, "source": source_payload(source)})


@news_user_required
@require_POST
def rss_source_toggle(request, pk):
    source = get_object_or_404(RSSSource, pk=pk)
    source.is_active = not source.is_active
    source.save(update_fields=("is_active", "updated_at"))
    return JsonResponse({"ok": True, "source": source_payload(source)})


@news_user_required
@require_POST
def rss_source_delete(request, pk):
    source = get_object_or_404(RSSSource, pk=pk)
    cache.delete(cache_key_for_source(source))
    source.delete()
    return JsonResponse({"ok": True})


@news_user_required
@require_POST
def rss_refresh_start(request):
    started, status = start_news_sources_refresh(force=True)
    return JsonResponse({"ok": True, "started": started, "status": status})


@news_user_required
def rss_refresh_status(request):
    status = add_scan_summary_to_status(cache.get(RSS_REFRESH_STATUS_KEY) or rss_refresh_status_payload("idle", ""))
    return JsonResponse({"ok": True, "status": status})


@news_user_required
@require_POST
def rss_delete_duplicate_items(request):
    deleted_count, deleted_ids = cleanup_duplicate_rss_items_by_title_prefix(prefix_length=50)
    source_counts = rss_source_item_counts()
    return JsonResponse({"ok": True, "deleted": deleted_count, "deleted_ids": deleted_ids, "source_counts": source_counts})


@news_user_required
@require_POST
def rss_ai_select(request):
    raw_ids = request.POST.getlist("rss_item_ids")
    if not raw_ids or len(raw_ids) > RSS_AI_SELECTION_LIMIT:
        return rss_error("Для відбору потрібно від 1 до 50 показаних новин.")
    try:
        item_ids = list(dict.fromkeys(int(value) for value in raw_ids))
        if any(value <= 0 or value > 2**63 - 1 for value in item_ids):
            raise ValueError
    except (ValueError, TypeError):
        return rss_error("Некоректний список RSS-новин.")
    run_id = request.POST.get("selection_run", "")
    if run_id:
        try:
            run_id = str(uuid.UUID(run_id))
        except (ValueError, TypeError, AttributeError):
            return rss_error("Некоректний ідентифікатор відбору.")
    previous_undo = request.session.get(RSS_UNDO_SESSION_KEY) or {}
    batches = []
    if run_id and previous_undo.get("type") == "ai_selection" and previous_undo.get("run_id") == run_id:
        batches = list(previous_undo.get("batches", []))
    if sum(len(batch["item_ids"]) for batch in batches) + len(item_ids) > RSS_PAGE_SIZE:
        return rss_error("Відбір обмежено новинами однієї сторінки.")
    available = {
        item["id"]: item for item in RSSNewsItem.objects.filter(
            pk__in=item_ids, source__is_active=True,
        ).values("id", "title", "description")
    }
    if len(available) != len(item_ids):
        return rss_error("Список новин змінився. Оновіть сторінку та повторіть відбір.", status=409)
    try:
        selected_ids = select_relevant_rss_news([available[item_id] for item_id in item_ids])
    except SyntaxControlError as error:
        return rss_error(str(error), status=502)
    with transaction.atomic():
        selected_at = timezone.now()
        changed_ids = list(RSSNewsItem.objects.select_for_update().filter(
            pk__in=selected_ids, source__is_active=True, is_selected=False,
        ).values_list("id", flat=True))
        if changed_ids:
            RSSNewsItem.objects.filter(pk__in=changed_ids).update(is_selected=True, updated_at=selected_at)
    if changed_ids:
        batches.append({"item_ids": changed_ids, "selected_at": selected_at.isoformat()})
        set_rss_undo(request, {"type": "ai_selection", "run_id": run_id, "batches": batches})
    persisted_ids = list(RSSNewsItem.objects.filter(pk__in=selected_ids, is_selected=True).values_list("id", flat=True))
    return JsonResponse({
        "ok": True, "processed": len(item_ids), "matched": len(persisted_ids),
        "newly_selected": len(changed_ids), "selected_ids": persisted_ids,
    })


@news_user_required
@require_POST
def rss_clear_selection(request):
    cleared = RSSNewsItem.objects.filter(is_selected=True).update(
        is_selected=False, updated_at=timezone.now(),
    )
    previous_undo = request.session.get(RSS_UNDO_SESSION_KEY) or {}
    if previous_undo.get("type") in {"selection", "ai_selection"}:
        request.session.pop(RSS_UNDO_SESSION_KEY, None)
    return JsonResponse({"ok": True, "cleared": cleared})


@news_user_required
@require_POST
def rss_item_select(request, pk):
    item = get_object_or_404(RSSNewsItem, pk=pk, source__is_active=True)
    old_value = item.is_selected
    item.is_selected = str(request.POST.get("is_selected", "")).lower() in {"1", "true", "on", "yes"}
    item.save(update_fields=("is_selected", "updated_at"))
    set_rss_undo(
        request,
        {"type": "selection", "item_id": item.pk, "old": old_value, "new": item.is_selected},
    )
    return JsonResponse({"ok": True, "id": item.pk, "is_selected": item.is_selected})


@news_user_required
@require_POST
def rss_transfer_selected(request):
    selected_ids = request.POST.getlist("rss_item_ids")
    if not selected_ids:
        return rss_error("Виберіть новини.")

    created = 0
    existed = 0
    errors = 0
    validator = URLValidator()
    items = RSSNewsItem.objects.filter(pk__in=selected_ids).only("id", "link")
    item_by_id = {str(item.pk): item for item in items}
    transferred_ids = []

    for selected_id in selected_ids:
        item = item_by_id.get(str(selected_id))
        if item is None:
            errors += 1
            continue
        original_url = str(item.link or "").strip()
        try:
            validator(original_url)
        except ValidationError:
            errors += 1
            logger.warning("RSS item has invalid URL for journal transfer", extra={"rss_item_id": item.pk})
            continue
        try:
            with transaction.atomic():
                if UserNews.objects.filter(journal_kind=UserNews.MAIN, original_url=original_url).exists():
                    existed += 1
                    continue
                article = UserNews(
                    original_url=original_url,
                    title="",
                    sentence_summary="",
                    paragraph_summary="",
                )
                save_user_news_article(article, request.user, created=True)
                created += 1
                transferred_ids.append(item.pk)
        except Exception:
            errors += 1
            logger.exception("Failed to transfer RSS item to news journal", extra={"rss_item_id": item.pk})

    if transferred_ids:
        RSSNewsItem.objects.filter(pk__in=transferred_ids).update(is_selected=False)
    return JsonResponse(
        {
            "ok": True,
            "created": created,
            "existed": existed,
            "errors": errors,
            "transferred_ids": transferred_ids,
        }
    )


@news_user_required
@require_POST
def rss_clear_items(request):
    items_to_delete = list(RSSNewsItem.objects.filter(is_selected=False).select_related("source"))
    snapshots = [rss_item_snapshot(item) for item in items_to_delete]
    deleted_count, _details = RSSNewsItem.objects.filter(is_selected=False).delete()
    delete_rss_cache_for_sources()
    source_counts = rss_source_item_counts()
    set_rss_undo(request, {"type": "clear", "items": snapshots})
    return JsonResponse({"ok": True, "deleted": deleted_count, "source_counts": source_counts})


@news_user_required
@require_POST
def rss_item_translate_title(request, pk):
    item = get_object_or_404(RSSNewsItem, pk=pk)
    old_title = item.title
    if not str(old_title or "").strip():
        return rss_error("Заголовок порожній.")
    if is_probably_ukrainian_title(old_title):
        return JsonResponse(
            {
                "ok": True,
                "translated": False,
                "title": item.title,
                "message": "Заголовок уже українською.",
            }
        )

    try:
        translated_title = translate_rss_title_to_ukrainian(old_title)
    except Exception:
        logger.exception("Failed to translate RSS title", extra={"rss_item_id": item.pk})
        return rss_error("Не вдалося перекласти заголовок.", status=500)

    translated_title = str(translated_title or "").strip()
    if not translated_title:
        return rss_error("Сервіс перекладу повернув порожній заголовок.", status=502)

    item.title = translated_title[:500]
    item.save(update_fields=("title", "search_text", "updated_at"))
    return JsonResponse(
        {
            "ok": True,
            "translated": item.title != old_title,
            "title": item.title,
            "message": "Заголовок перекладено.",
        }
    )


@news_user_required
@require_POST
def rss_translate_titles(request):
    item_ids = [
        int(item_id)
        for item_id in request.POST.getlist("rss_item_ids")
        if str(item_id).isdigit()
    ]
    if not item_ids:
        return rss_error("На сторінці немає новин для перекладу.")
    started, status = start_rss_translate(item_ids)
    return JsonResponse({"ok": True, "started": started, "status": status})


@news_user_required
def rss_translate_status(request):
    status = cache.get(RSS_TRANSLATE_STATUS_KEY) or rss_translate_status_payload("idle", "")
    return JsonResponse({"ok": True, "status": status})


@news_user_required
@require_POST
def rss_undo(request):
    payload = request.session.pop(RSS_UNDO_SESSION_KEY, None)
    request.session.modified = True
    if not payload:
        return rss_error("Немає дії для повернення.")
    action_type = payload.get("type")
    if action_type == "ai_selection":
        restored = 0
        # Also accept a single-batch undo created by the earlier deployed version.
        batches = payload.get("batches") or [payload]
        with transaction.atomic():
            for batch in batches:
                restored += RSSNewsItem.objects.filter(
                    pk__in=batch.get("item_ids", []), is_selected=True,
                    updated_at=parse_datetime(batch.get("selected_at", "")),
                ).update(is_selected=False, updated_at=timezone.now())
        return JsonResponse({"ok": True, "type": "ai_selection", "restored": restored})
    if action_type == "selection":
        item = get_object_or_404(RSSNewsItem, pk=payload.get("item_id"))
        item.is_selected = bool(payload.get("old"))
        item.save(update_fields=("is_selected", "updated_at"))
        return JsonResponse({"ok": True, "type": "selection", "item_id": item.pk, "is_selected": item.is_selected})
    if action_type == "clear":
        restored = 0
        for snapshot in payload.get("items", []):
            published_at = snapshot.get("published_at")
            RSSNewsItem.objects.update_or_create(
                item_uid=snapshot["item_uid"],
                defaults={
                    "source_id": snapshot["source_id"],
                    "title": snapshot["title"],
                    "description": snapshot["description"],
                    "search_text": snapshot["search_text"],
                    "link": snapshot["link"],
                    "original_source_name": snapshot.get("original_source_name", ""),
                    "image_url": snapshot.get("image_url", ""),
                    "published_at": timezone.datetime.fromisoformat(published_at) if published_at else None,
                    "is_selected": bool(snapshot["is_selected"]),
                },
            )
            restored += 1
        delete_rss_cache_for_sources()
        return JsonResponse({"ok": True, "type": "clear", "restored": restored})
    return rss_error("Невідома дія для повернення.")


def iter_opml_outlines(element):
    for outline in element.iter():
        if outline.tag.split("}")[-1] == "outline":
            yield outline


@news_user_required
@require_POST
def rss_opml_import(request):
    uploaded_file = request.FILES.get("opml_file")
    if not uploaded_file:
        return rss_error("Оберіть OPML/XML файл.")
    if not uploaded_file.name.lower().endswith((".opml", ".xml")):
        return rss_error("Файл має бути .opml або .xml.")
    max_size = int(getattr(settings, "NEWS_OPML_MAX_BYTES", 1_000_000))
    if uploaded_file.size > max_size:
        return rss_error("OPML файл завеликий.")
    try:
        root = ElementTree.fromstring(uploaded_file.read())
    except ElementTree.ParseError:
        return rss_error("Не вдалося прочитати OPML/XML файл.")

    added = 0
    skipped = 0
    errors = 0
    seen_feed_urls = set()
    existing_feed_urls = set(RSSSource.objects.values_list("feed_url", flat=True))
    new_sources = []
    for outline in iter_opml_outlines(root):
        feed_url = normalize_rss_url(outline.attrib.get("xmlUrl"))
        if not feed_url:
            continue
        if feed_url in seen_feed_urls or feed_url in existing_feed_urls:
            skipped += 1
            continue
        seen_feed_urls.add(feed_url)
        try:
            validate_public_feed_url(feed_url)
        except ValueError:
            errors += 1
            continue
        name = (
            str(outline.attrib.get("title") or outline.attrib.get("text") or feed_url)
            .strip()
        )
        new_sources.append(
            RSSSource(
                name=name,
                feed_url=feed_url,
                site_url=normalize_rss_url(outline.attrib.get("htmlUrl")),
            )
        )
        added += 1
    if new_sources:
        RSSSource.objects.bulk_create(new_sources)
    return JsonResponse({"ok": True, "added": added, "skipped": skipped, "errors": errors})


@news_user_required
def rss_opml_export(request):
    sources = RSSSource.objects.order_by("sort_order", "name", "id")
    if request.GET.get("active") == "1":
        sources = sources.filter(is_active=True)
    opml = ElementTree.Element("opml", {"version": "1.0"})
    head = ElementTree.SubElement(opml, "head")
    ElementTree.SubElement(head, "title").text = "RSS feeds"
    ElementTree.SubElement(head, "dateCreated").text = timezone.now().isoformat()
    body = ElementTree.SubElement(opml, "body")
    for source in sources:
        attrs = {
            "text": source.name,
            "title": source.name,
            "type": "rss",
            "xmlUrl": source.feed_url,
        }
        if source.site_url:
            attrs["htmlUrl"] = source.site_url
        ElementTree.SubElement(body, "outline", attrs)
    content = ElementTree.tostring(opml, encoding="utf-8", xml_declaration=True)
    filename = f"rss-feeds-{timezone.localdate().isoformat()}.opml"
    response = HttpResponse(content, content_type="text/x-opml; charset=utf-8")
    response["Content-Disposition"] = content_disposition_header(True, filename)
    return response


def default_journal_screen_period():
    current_date = timezone.localdate()
    current_timezone = timezone.get_current_timezone()
    start = timezone.make_aware(
        datetime.combine(current_date - timedelta(days=1), time(hour=16)),
        current_timezone,
    )
    end = timezone.make_aware(
        datetime.combine(current_date + timedelta(days=1), time.min),
        current_timezone,
    )
    return start, end


def short_descriptions_export_period(current_moment=None):
    current_moment = timezone.localtime(current_moment or timezone.now())
    current_date = current_moment.date()
    current_time = current_moment.time()
    current_timezone = timezone.get_current_timezone()
    day_start_time = time(hour=7)
    day_end_time = time(hour=16, minute=1)
    night_start_time = time(hour=16, minute=1)

    if day_start_time <= current_time < day_end_time:
        start_date = current_date
        start_time = day_start_time
        end_date = current_date
        end_time = day_end_time
    elif current_time >= night_start_time:
        start_date = current_date
        start_time = night_start_time
        end_date = current_date + timedelta(days=1)
        end_time = day_start_time
    else:
        start_date = current_date - timedelta(days=1)
        start_time = night_start_time
        end_date = current_date
        end_time = day_start_time

    start = timezone.make_aware(
        datetime.combine(start_date, start_time),
        current_timezone,
    )
    end = timezone.make_aware(
        datetime.combine(end_date, end_time),
        current_timezone,
    )
    return start, end


def selected_short_descriptions_document_date(current_moment=None):
    current_moment = timezone.localtime(current_moment or timezone.now())
    if current_moment.time() >= time(hour=19):
        return current_moment.date() + timedelta(days=1)
    return current_moment.date()


def wide_export_period(selected_date=None, current_moment=None):
    current_timezone = timezone.get_current_timezone()
    if selected_date:
        start_date = selected_date
    else:
        current_moment = timezone.localtime(current_moment or timezone.now())
        start_date = current_moment.date()
        if current_moment.time() < time(hour=16):
            start_date -= timedelta(days=1)

    start = timezone.make_aware(
        datetime.combine(start_date, time(hour=16)),
        current_timezone,
    )
    end = timezone.make_aware(
        datetime.combine(start_date + timedelta(days=1), time(hour=16)),
        current_timezone,
    )
    return start, end


def mark_articles_outside_current_reports(articles):
    current_moment = timezone.now()
    wide_start, wide_end = wide_export_period(current_moment=current_moment)
    short_start, short_end = short_descriptions_export_period(current_moment)
    marked_articles = list(articles)
    for article in marked_articles:
        created_at = timezone.localtime(article.created_at)
        in_wide_period = wide_start <= created_at < wide_end
        in_short_period = short_start <= created_at < short_end
        article.is_outside_current_report_period = not (in_wide_period or in_short_period)
    return marked_articles


@news_user_required
@require_POST
def syntax_control(request):
    try:
        request_data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"error": "Невірний формат запиту."}, status=400)

    fields = {
        name: str(request_data.get(name, ""))[:10000]
        for name in (("title", "paragraph_summary") if journal_kind(request) == UserNews.PRESENTATIONS else ("title", "sentence_summary", "paragraph_summary"))
    }
    if not any(value.strip() for value in fields.values()):
        return JsonResponse(
            {"error": "Заповніть хоча б одне текстове поле."},
            status=400,
        )

    try:
        control_result = (run_syntax_control(fields, presentation=True) if journal_kind(request) == UserNews.PRESENTATIONS else run_syntax_control(fields))
    except SyntaxControlError as error:
        return JsonResponse({"error": str(error)}, status=503)
    return JsonResponse(control_result)


@news_user_required
@require_POST
def field_text_action(request):
    try:
        request_data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"error": "Невірний формат запиту."}, status=400)

    field_name = str(request_data.get("field", ""))
    action = str(request_data.get("action", ""))
    text = str(request_data.get("text", ""))[:10000]
    if field_name not in ({"title", "paragraph_summary"} if journal_kind(request) == UserNews.PRESENTATIONS else {"title", "sentence_summary", "paragraph_summary"}):
        return JsonResponse({"error": "Невідоме поле форми."}, status=400)
    if action not in {"translate", "syntax", "shorten"}:
        return JsonResponse({"error": "Невідома дія ШІ."}, status=400)
    if not text.strip():
        return JsonResponse({"error": "Поле порожнє."}, status=400)

    try:
        result = run_field_text_action(field_name, text, action)
    except SyntaxControlError as error:
        return JsonResponse({"error": str(error)}, status=503)
    return JsonResponse(result)


@news_user_required
@require_POST
def final_news_variant(request):
    try:
        request_data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"error": "Невірний формат запиту."}, status=400)

    title = str(request_data.get("title", ""))[:1000]
    sentence_summary = str(request_data.get("sentence_summary", ""))[:1000]
    paragraph_summary = str(request_data.get("paragraph_summary", ""))[:10000]
    if not title.strip() or not paragraph_summary.strip():
        return JsonResponse(
            {"error": "Заповніть заголовок і короткий опис в абзаці."},
            status=400,
        )

    try:
        fields = (make_final_news_variant(title, "", paragraph_summary, presentation=True)
                  if journal_kind(request) == UserNews.PRESENTATIONS else make_final_news_variant(title, sentence_summary, paragraph_summary))
    except SyntaxControlError as error:
        return JsonResponse({"error": str(error)}, status=503)
    return JsonResponse({"fields": fields})


def process_news_fields(
    source_url,
    current_country="",
    current_title="",
    current_sentence_summary="",
    current_paragraph_summary="",
    current_event_time="",
    article_text="",
    presentation=False,
):
    generated_fields = {}
    event_time_warning = ""
    supplied_article_text = str(article_text or "").strip()
    if not source_url and not supplied_article_text:
        if not (current_sentence_summary or current_paragraph_summary):
            raise ValidationError("Введіть посилання на новину.")
        if not presentation and not current_country:
            generated_fields["country"] = primary_country_for_text(
                current_paragraph_summary or current_sentence_summary
            )
        if not current_event_time:
            try:
                generated_fields["event_time"] = research_event_time(
                    "",
                    current_title,
                    current_sentence_summary or current_paragraph_summary,
                )
            except SyntaxControlError as error:
                event_time_warning = str(error)
        return generated_fields, event_time_warning

    article_text = supplied_article_text or fetch_article_text(source_url)
    generated_fields = (generate_news_fields(source_url, article_text, presentation=True)
                        if presentation else generate_news_fields(source_url, article_text))
    generated_fields.pop("event_time", None)
    if not presentation and not current_country:
        generated_fields["country"] = primary_country_for_text(
            current_paragraph_summary
            or generated_fields.get("paragraph_summary", "")
            or current_sentence_summary
            or generated_fields.get("sentence_summary", "")
        )
    if not current_event_time:
        try:
            generated_fields["event_time"] = research_event_time(
                source_url,
                generated_fields.get("title", "") or current_title,
                generated_fields.get("sentence_summary", "")
                or current_sentence_summary
                or generated_fields.get("paragraph_summary", "")
                or current_paragraph_summary,
            )
        except SyntaxControlError as error:
            event_time_warning = str(error)
    return generated_fields, event_time_warning


@news_user_required
@require_POST
def process_source(request):
    try:
        request_data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"error": "Невірний формат запиту."}, status=400)

    source_url = str(request_data.get("original_url", "")).strip()
    current_country = str(request_data.get("country", "")).strip()
    current_title = str(request_data.get("title", "")).strip()
    current_sentence_summary = str(request_data.get("sentence_summary", "")).strip()
    current_paragraph_summary = str(request_data.get("paragraph_summary", "")).strip()
    current_event_time = str(request_data.get("event_time", "")).strip()
    if journal_kind(request) == UserNews.PRESENTATIONS:
        current_country = current_sentence_summary = ""
    use_paragraph_text = request_data.get("use_paragraph_text") is True
    if use_paragraph_text and not current_paragraph_summary:
        return JsonResponse(
            {"error": "Заповніть поле «Короткий опис в абзаці»."},
            status=400,
        )
    try:
        generated_fields, event_time_warning = process_news_fields(
            source_url,
            current_country,
            current_title,
            current_sentence_summary,
            current_paragraph_summary,
            current_event_time,
            article_text=current_paragraph_summary if use_paragraph_text else "",
            **({"presentation": True} if journal_kind(request) == UserNews.PRESENTATIONS else {}),
        )
    except ValidationError as error:
        return JsonResponse({"error": "; ".join(error.messages)}, status=400)
    except (SourceFetchError, SyntaxControlError) as error:
        return JsonResponse({"error": str(error)}, status=503)
    except Exception:
        logger.exception("Unexpected error while processing a news source")
        return JsonResponse(
            {
                "error": (
                    "Сервер не зміг обробити це посилання. "
                    "Деталі записано в журналі сервера."
                )
            },
            status=500,
        )
    response_data = {"fields": generated_fields}
    if event_time_warning:
        response_data["warning"] = event_time_warning
    return JsonResponse(response_data)


@news_user_required
@require_POST
def source_image(request):
    try:
        request_data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"error": "Невірний формат запиту."}, status=400)

    source_url = str(request_data.get("original_url", "")).strip()
    if not source_url:
        return JsonResponse({"image_url": ""})

    saved_photo = articles_for(request).filter(original_url=source_url).exclude(source_photo="").first()
    if saved_photo:
        return JsonResponse({"image_url": saved_photo.source_photo.url})

    try:
        image_url = fetch_article_image_url(source_url)
    except SourceFetchError:
        return JsonResponse({"image_url": ""})
    return JsonResponse({"image_url": image_url})


@news_user_required
@require_POST
def export_word(request):
    fields = {
        "original_url": str(request.POST.get("original_url", ""))[:1000],
        "country": str(request.POST.get("country", ""))[:100],
        "sentence_summary": str(request.POST.get("sentence_summary", ""))[:500],
        "title": str(request.POST.get("title", ""))[:250],
        "paragraph_summary": str(request.POST.get("paragraph_summary", ""))[:10000],
    }
    document = build_news_document(fields)
    response = HttpResponse(
        document.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )
    response["Content-Disposition"] = 'attachment; filename="news.docx"'
    return response


def journal_articles_for_filters(search_query="", selected_date=None, kind=UserNews.MAIN):
    articles = filtered_journal_articles(search_query, selected_date, kind=kind)
    if not selected_date:
        period_start, period_end = default_journal_screen_period()
        articles = articles.filter(created_at__gte=period_start, created_at__lt=period_end)
    return articles


def country_sort_rank(value):
    normalized = str(value or "").strip().casefold()
    if normalized in {"україна", "ukraine"}:
        return 0
    if normalized in {"рф", "росія", "российская федерация", "russia", "ru"}:
        return 1
    if normalized in {"сша", "usa", "united states", "united states of america"}:
        return 2
    if normalized:
        return 3
    return 4


def save_journal_sort_order(articles):
    ordered_articles = list(articles)
    if not ordered_articles:
        return ordered_articles
    for index, article in enumerate(ordered_articles):
        article.sort_order = index
    UserNews.objects.bulk_update(ordered_articles, ["sort_order"])
    return ordered_articles


@news_user_required
def journal(request):
    search_query = request.GET.get("q", "").strip()
    created_date = request.GET.get("created_date", "").strip()
    selected_sort = request.GET.get("sort", "").strip()
    selected_date = None
    if created_date:
        try:
            selected_date = date.fromisoformat(created_date)
        except ValueError:
            messages.warning(request, "Невірний формат дати фільтра.")
    articles = journal_articles_for_filters(search_query, selected_date, kind=journal_kind(request))
    if journal_kind(request) == UserNews.MAIN and selected_sort == "wide":
        articles = articles.annotate(
            wide_sort_order=Case(
                When(wide_output=UserNews.WIDE_OUTPUT_1, then=Value(0)),
                When(wide_output=UserNews.WIDE_OUTPUT_2, then=Value(1)),
                When(wide_output=UserNews.WIDE_OUTPUT_CONCLUSION, then=Value(2)),
                When(wide_output=UserNews.WIDE_OUTPUT_EXCLUDE, then=Value(3)),
                default=Value(4),
                output_field=IntegerField(),
            )
        ).order_by("wide_sort_order", "sort_order", "-created_at", "-id")
        articles = save_journal_sort_order(articles)
    elif journal_kind(request) == UserNews.MAIN and selected_sort == "short":
        articles = save_journal_sort_order(
            sorted(
                articles,
                key=lambda article: (
                    country_sort_rank(article.country),
                    (article.sentence_summary or "").casefold(),
                    (article.title or "").casefold(),
                    article.pk,
                ),
            )
        )
    if journal_kind(request) == UserNews.MAIN:
        articles = mark_articles_outside_current_reports(articles)
    query_params = request.GET.copy()
    query_params.pop("sort", None)
    wide_query_params = query_params.copy()
    short_query_params = query_params.copy()
    wide_query_params["sort"] = "wide"
    short_query_params["sort"] = "short"
    wide_sort_query = wide_query_params.urlencode()
    short_sort_query = short_query_params.urlencode()

    return render_journal(
        request,
        "news/journal.html",
        {
            "articles": articles,
            "search_query": search_query,
            "created_date": created_date,
            "selected_sort": selected_sort,
            "wide_sort_query": wide_sort_query,
            "short_sort_query": short_sort_query,
        },
    )

def journal_filter_from_request(request):
    search_query = request.POST.get("q", "").strip()
    created_date = request.POST.get("created_date", "").strip()
    selected_date = None
    if created_date:
        try:
            selected_date = date.fromisoformat(created_date)
        except ValueError:
            selected_date = None
    return search_query, created_date, selected_date


@news_user_required
@require_POST
def compare_visible_news(request):
    pasted_text = str(request.POST.get("comparison_text", "")).strip()
    if not pasted_text:
        return JsonResponse({"ok": False, "error": "Вставте список новин для порівняння."}, status=400)
    if len(pasted_text) > 30000:
        return JsonResponse(
            {"ok": False, "error": "Список для порівняння не повинен перевищувати 30 000 символів."},
            status=400,
        )

    article_ids = []
    for raw_id in request.POST.getlist("article_ids"):
        try:
            article_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if article_id > 0 and article_id not in article_ids:
            article_ids.append(article_id)
    if not article_ids:
        return JsonResponse({"ok": False, "error": "На екрані немає новин для порівняння."}, status=400)

    search_query, _, selected_date = journal_filter_from_request(request)
    allowed_articles = journal_articles_for_filters(search_query, selected_date, kind=journal_kind(request)).filter(pk__in=article_ids)
    articles_by_id = {article.pk: article for article in allowed_articles}
    visible_articles = [articles_by_id[article_id] for article_id in article_ids if article_id in articles_by_id]
    if not visible_articles:
        return JsonResponse({"ok": False, "error": "Виведені новини не знайдено."}, status=400)

    ai_articles = [
        {
            "id": article.pk,
            "short_description": str((article.paragraph_summary if journal_kind(request) == UserNews.PRESENTATIONS else article.sentence_summary) or "")[:500],
        }
        for article in visible_articles
    ]
    try:
        matches = find_duplicate_news(pasted_text, ai_articles)
    except SyntaxControlError as error:
        return JsonResponse({"ok": False, "error": str(error)}, status=503)
    except Exception:
        logger.exception("Unexpected error while comparing visible news")
        return JsonResponse(
            {"ok": False, "error": "Не вдалося порівняти новини. Спробуйте ще раз."},
            status=500,
        )

    short_descriptions_by_id = {
        article.pk: (article.paragraph_summary if journal_kind(request) == UserNews.PRESENTATIONS else article.sentence_summary) for article in visible_articles
    }
    duplicates = [
        {
            "article_id": match["article_id"],
            "short_description": short_descriptions_by_id[match["article_id"]],
            "pasted_fragment": match["pasted_fragment"],
            "explanation": match["explanation"],
        }
        for match in matches
        if match["article_id"] in short_descriptions_by_id
    ]
    return JsonResponse({"ok": True, "duplicates": duplicates})


def normalize_visible_article_order(articles):
    needs_update = any(article.sort_order != index for index, article in enumerate(articles))
    if not needs_update:
        return
    for index, article in enumerate(articles):
        article.sort_order = index
    UserNews.objects.bulk_update(articles, ["sort_order"])


@news_user_required
@require_POST
@guard_article_write
def move_article(request, pk):
    direction = request.POST.get("direction")
    target_position = request.POST.get("position")
    if direction not in {"up", "down"} and target_position in (None, ""):
        return JsonResponse({"ok": False, "error": "Невірний напрямок або позиція."}, status=400)

    search_query, _, selected_date = journal_filter_from_request(request)
    articles = list(journal_articles_for_filters(search_query, selected_date, kind=journal_kind(request)))
    normalize_visible_article_order(articles)
    position = next((index for index, article in enumerate(articles) if article.pk == pk), None)
    if position is None:
        return JsonResponse({"ok": False, "error": "Новину не знайдено у поточному списку."}, status=404)

    if target_position not in (None, ""):
        try:
            new_position = int(target_position)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "error": "Невірна позиція."}, status=400)
        if new_position < 0 or new_position >= len(articles):
            return JsonResponse({"ok": False, "error": "Позиція поза межами списку."}, status=400)
        if new_position == position:
            return JsonResponse(
                {"ok": True, "moved": False, "order": [article.pk for article in articles]}
            )
        current_article = articles.pop(position)
        articles.insert(new_position, current_article)
        for index, article in enumerate(articles):
            article.sort_order = index
        UserNews.objects.bulk_update(articles, ["sort_order"])
        return JsonResponse(
            {"ok": True, "moved": True, "order": [article.pk for article in articles]}
        )

    if direction not in {"up", "down"}:
        return JsonResponse({"ok": False, "error": "Невірний напрямок."}, status=400)
    swap_position = position - 1 if direction == "up" else position + 1
    if swap_position < 0 or swap_position >= len(articles):
        return JsonResponse({"ok": True, "moved": False})

    current_article = articles[position]
    other_article = articles[swap_position]
    current_article.sort_order, other_article.sort_order = other_article.sort_order, current_article.sort_order
    UserNews.objects.bulk_update([current_article, other_article], ["sort_order"])
    return JsonResponse({"ok": True, "moved": True})

@news_user_required
@require_POST
@guard_article_write
def update_wide_output(request, pk):
    article = get_object_or_404(articles_for(request), pk=pk)
    wide_output = request.POST.get("wide_output", "")
    allowed_values = {choice[0] for choice in UserNews.WIDE_OUTPUT_CHOICES}
    if wide_output not in allowed_values:
        return JsonResponse({"ok": False, "error": "Невірне значення висновку."}, status=400)
    article.wide_output = wide_output
    article.updated_by = request.user
    article.save(update_fields=("wide_output", "updated_by", "updated_at"))
    return JsonResponse(
        {
            "ok": True,
            "wide_output": article.wide_output,
            "label": article.get_wide_output_display(),
        }
    )


@news_user_required
@require_POST
@guard_article_write
def update_short_output(request, pk):
    article = get_object_or_404(articles_for(request), pk=pk)
    short_output = request.POST.get("short_output", "")
    allowed_values = {choice[0] for choice in UserNews.SHORT_OUTPUT_CHOICES}
    if short_output not in allowed_values:
        return JsonResponse({"ok": False, "error": "Невірне значення короткого висновку."}, status=400)
    article.short_output = short_output
    article.updated_by = request.user
    article.save(update_fields=("short_output", "updated_by", "updated_at"))
    return JsonResponse(
        {
            "ok": True,
            "short_output": article.short_output,
            "label": article.get_short_output_display(),
        }
    )


@news_user_required
@require_POST
@guard_article_write
def rate_article(request, pk):
    article = get_object_or_404(articles_for(request), pk=pk)
    try:
        rating = rate_news_importance(
            article.title,
            "\n\n".join(
                part
                for part in (article.sentence_summary, article.paragraph_summary)
                if str(part or "").strip()
            ),
            article.created_at,
        )
    except SyntaxControlError as error:
        return JsonResponse({"ok": False, "error": str(error)}, status=503)
    except Exception:
        logger.exception("Unexpected error while rating news article", extra={"article_id": article.pk})
        return JsonResponse(
            {"ok": False, "error": "Не вдалося оцінити новину. Спробуйте ще раз."},
            status=500,
        )

    article.rating = rating
    article.updated_by = request.user
    article.save(update_fields=("rating", "updated_by", "updated_at"))
    return JsonResponse({"ok": True, "rating": rating, "label": f"{rating}/10"})


@news_user_required
@require_POST
@guard_article_write
def delete_article(request, pk):
    article = get_object_or_404(articles_for(request), pk=pk)
    article.delete()
    return JsonResponse({"ok": True, "deleted_id": pk})


def journal_export_articles_for_request(request):
    search_query, created_date, selected_date_filter = journal_filter_from_request(request)
    try:
        selected_date = date.fromisoformat(created_date)
    except ValueError:
        selected_date = timezone.localdate()
    period_start, period_end = wide_export_period(selected_date_filter)
    articles = list(
        filtered_journal_articles(search_query).filter(
            wide_output__in=(
                UserNews.WIDE_OUTPUT_1,
                UserNews.WIDE_OUTPUT_2,
                UserNews.WIDE_OUTPUT_CONCLUSION,
            ),
            created_at__gte=period_start,
            created_at__lt=period_end,
        )
    )
    return articles, selected_date


def news_journal_filename(extension):
    generated_date = timezone.localdate().strftime("%d.%m.%Y")
    return f"\u0406\u043d\u0444\u043e\u0440\u043c\u0430\u0446\u0456\u0439\u043d\u0435 \u0437\u0432\u0435\u0434\u0435\u043d\u043d\u044f \u0441\u0442\u0430\u043d\u043e\u043c \u043d\u0430 {generated_date} \u0440.{extension}"


def convert_docx_to_pdf(docx_bytes):
    converter = shutil.which("soffice") or shutil.which("libreoffice")
    if not converter:
        raise RuntimeError(
            "\u0414\u043b\u044f PDF \u043e\u0434\u0438\u043d-\u0432-\u043e\u0434\u0438\u043d \u044f\u043a Word \u043d\u0430 \u0441\u0435\u0440\u0432\u0435\u0440\u0456 \u043f\u043e\u0442\u0440\u0456\u0431\u0435\u043d LibreOffice/soffice."
        )

    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        home_path = temp_path / "home"
        cache_path = temp_path / "cache"
        config_path = temp_path / "config"
        runtime_path = temp_path / "runtime"
        profile_path = temp_path / "lo-profile"
        for directory in (home_path, cache_path, config_path, runtime_path, profile_path):
            directory.mkdir(parents=True, exist_ok=True)

        docx_path = temp_path / "news.docx"
        pdf_path = temp_path / "news.pdf"
        docx_path.write_bytes(docx_bytes)
        env = {
            **os.environ,
            "HOME": str(home_path),
            "XDG_CACHE_HOME": str(cache_path),
            "XDG_CONFIG_HOME": str(config_path),
            "XDG_RUNTIME_DIR": str(runtime_path),
        }
        result = subprocess.run(
            [
                converter,
                f"-env:UserInstallation={profile_path.as_uri()}",
                "--headless",
                "--nologo",
                "--nodefault",
                "--nofirststartwizard",
                "--nolockcheck",
                "--convert-to",
                "pdf",
                "--outdir",
                str(temp_path),
                str(docx_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=env,
        )
        if result.returncode != 0 or not pdf_path.exists():
            details = (result.stderr or result.stdout or "").strip()
            raise RuntimeError(
                "\u041d\u0435 \u0432\u0434\u0430\u043b\u043e\u0441\u044f \u0441\u0444\u043e\u0440\u043c\u0443\u0432\u0430\u0442\u0438 PDF \u043e\u0434\u0438\u043d-\u0432-\u043e\u0434\u0438\u043d \u044f\u043a Word. "
                f"{details}"
            )
        return pdf_path.read_bytes()



@news_user_required
@require_POST
def journal_export_word(request):
    articles, selected_date = journal_export_articles_for_request(request)
    if not articles:
        messages.warning(request, "\u041d\u0435\u043c\u0430\u0454 \u043d\u043e\u0432\u0438\u043d \u0456\u0437 \u043f\u043e\u0437\u043d\u0430\u0447\u043a\u043e\u044e \u0443 \u043a\u043e\u043b\u043e\u043d\u0446\u0456 \u0428\u0438\u0440\u043e\u043a\u0435 \u0434\u043b\u044f Word-\u0444\u0430\u0439\u043b\u0443.")
        return redirect(route_for(request, "journal"))

    document = build_news_journal_document(articles, selected_date)
    response = HttpResponse(
        document.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )
    response["Content-Disposition"] = content_disposition_header(
        True,
        news_journal_filename(".docx"),
    )
    return response


@news_user_required
@require_POST
def journal_export_pdf(request):
    articles, selected_date = journal_export_articles_for_request(request)
    if not articles:
        messages.warning(request, "\u041d\u0435\u043c\u0430\u0454 \u043d\u043e\u0432\u0438\u043d \u0456\u0437 \u043f\u043e\u0437\u043d\u0430\u0447\u043a\u043e\u044e \u0443 \u043a\u043e\u043b\u043e\u043d\u0446\u0456 \u0428\u0438\u0440\u043e\u043a\u0435 \u0434\u043b\u044f PDF-\u0444\u0430\u0439\u043b\u0443.")
        return redirect(route_for(request, "journal"))

    document = build_news_journal_document(articles, selected_date)
    try:
        pdf_bytes = convert_docx_to_pdf(document.getvalue())
    except RuntimeError as error:
        messages.error(request, str(error))
        return redirect(route_for(request, "journal"))

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(
        True,
        news_journal_filename(".pdf"),
    )
    return response


@news_user_required
@require_POST
def selected_short_descriptions_word(request):
    articles = selected_short_descriptions_articles(request)
    if not articles:
        messages.warning(request, "Немає новин із позначкою у колонці Коротке для Word-файлу.")
        return redirect(route_for(request, "journal"))

    document = build_selected_short_descriptions_document(
        articles,
        current_date=selected_short_descriptions_document_date(),
    )
    response = HttpResponse(
        document.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
    )
    response["Content-Disposition"] = (
        'attachment; filename="selected-short-news.docx"'
    )
    return response


@news_user_required
@require_POST
def selected_articles_txt(request):
    selected_ids = []
    for raw_id in request.POST.getlist("selected_articles"):
        try:
            article_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if 0 < article_id <= 9223372036854775807 and article_id not in selected_ids:
            selected_ids.append(article_id)
    articles_by_id = {
        article.pk: article
        for article in UserNews.objects.filter(
            journal_kind=UserNews.MAIN, pk__in=selected_ids,
        ).only("pk", "title", "paragraph_summary")
    }
    blocks = []
    for article_id in selected_ids:
        article = articles_by_id.get(article_id)
        if article is None:
            continue
        title = " ".join(article.title.split())
        description = " ".join(article.paragraph_summary.split())
        blocks.append("\r\n\r\n".join(part for part in (title, description) if part))
    if not blocks:
        messages.warning(request, "Оберіть хоча б одну новину для вивантаження в TXT.")
        return redirect("news:journal")
    text = "\r\n\r\n\r\n".join(blocks) + "\r\n"
    response = HttpResponse(text.encode("utf-8-sig"), content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="selected-news.txt"'
    return response


def selected_short_descriptions_articles(request):
    search_query, _, _ = journal_filter_from_request(request)
    period_start, period_end = short_descriptions_export_period()
    return list(
        filtered_journal_articles(search_query).filter(
            short_output=UserNews.SHORT_OUTPUT_INCLUDE,
            created_at__gte=period_start,
            created_at__lt=period_end,
        )
    )


@news_user_required
@require_POST
def selected_short_descriptions_presentation(request):
    articles = selected_short_descriptions_articles(request)
    if not articles:
        messages.warning(request, "Немає новин із позначкою у колонці Коротке для Word-файлу.")
        return redirect(route_for(request, "journal"))
    try:
        presentation = build_selected_short_descriptions_presentation(articles)
    except ImportError:
        messages.error(request, "Для формування презентації потрібно встановити python-pptx.")
        return redirect(route_for(request, "journal"))

    response = HttpResponse(
        presentation.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )
    response["Content-Disposition"] = content_disposition_header(
        True,
        f"news_{timezone.localdate().isoformat()}.pptx",
    )
    return response


@news_user_required
def article_create(request):
    form_class = PresentationNewsForm if journal_kind(request) == UserNews.PRESENTATIONS else UserNewsForm
    if request.method == "POST":
        form = form_class(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            article = form.save(commit=False)
            article.journal_kind = journal_kind(request)
            save_user_news_article(article, request.user, created=True)
            messages.success(request, "Новину створено.")
            return redirect(route_for(request, "journal"))
    else:
        form = form_class(user=request.user)
    return render_journal(
        request,
        "news/article_form.html",
        {"form": form, "page_title": "Створити новину"},
    )


def rss_source_snapshot_for_article(article):
    original_url = str(getattr(article, "original_url", "") or "").strip()
    if not original_url:
        return None
    rss_item = (
        RSSNewsItem.objects.select_related("source")
        .filter(link=original_url)
        .order_by("-published_at", "-created_at", "-id")
        .first()
    )
    if not rss_item:
        return None
    title = " ".join(str(rss_item.title or "").split())
    description = " ".join(str(rss_item.description or "").split())
    if not title and not description:
        return None
    return {
        "source_name": rss_item.source_name,
        "title": title,
        "description": description,
        "text": "\n".join(part for part in (title, description) if part),
    }


@news_user_required
@transaction.atomic
def article_edit(request, pk):
    article = get_object_or_404(articles_for(request).select_for_update(of=("self",)).select_related("editing_user"), pk=pk)
    card_lock_message = lock_message(article, request.user)
    card_token = None
    form_class = PresentationNewsForm if journal_kind(request) == UserNews.PRESENTATIONS else UserNewsForm
    if request.method == "POST":
        if card_lock_message:
            messages.error(request, card_lock_message)
            return redirect(route_for(request, "article_edit"), pk=article.pk)
        if (article.editing_token or request.POST.get("editing_token")) and (
            article.editing_user_id != request.user.pk
            or str(article.editing_token) != request.POST.get("editing_token", "")
        ):
            messages.error(request, "Право редагування втрачено. Відкрийте картку повторно.")
            return redirect(route_for(request, "article_edit"), pk=article.pk)
        if article.is_editing_locked:
            messages.error(request, "Ця новина заблокована для редагування.")
            return redirect(route_for(request, "article_edit"), pk=article.pk)
        form = form_class(
            request.POST,
            request.FILES,
            instance=article,
            user=request.user,
        )
        if form.is_valid():
            article = form.save(commit=False)
            save_user_news_article(article, request.user)
            release_card(article)
            messages.success(request, "Новину оновлено.")
            return redirect(route_for(request, "journal"))
        card_token = acquire_card(article, request.user)
    else:
        card_token = acquire_card(article, request.user)
        form = form_class(instance=article, user=request.user)
        if article.is_editing_locked or card_lock_message:
            for field in form.fields.values():
                field.disabled = True
    return render_journal(
        request,
        "news/article_form.html",
        {
            "form": form,
            "article": article,
            "note_form": NewsNoteForm(),
            "page_title": "Редагувати новину",
            "rss_source_snapshot": rss_source_snapshot_for_article(article),
            "card_lock_message": card_lock_message,
            "card_edit_token": card_token,
        },
    )


@news_user_required
@require_POST
@transaction.atomic
def article_edit_lease(request, pk):
    article = get_object_or_404(articles_for(request).select_for_update(of=("self",)).select_related("editing_user"), pk=pk)
    if (article.editing_user_id != request.user.pk
            or str(article.editing_token) != request.POST.get("editing_token", "")):
        return JsonResponse({"ok": False, "error": lock_message(article, request.user)
                             or "Право редагування втрачено. Відкрийте картку повторно."}, status=409)
    if request.POST.get("action") == "release":
        release_card(article)
    elif article.is_editing_locked:
        return JsonResponse({"ok": False, "error": "Ця новина заблокована для редагування."}, status=409)
    else:
        article.editing_expires_at = timezone.now() + timedelta(seconds=LEASE_SECONDS)
        article.save(update_fields=("editing_expires_at",))
    return JsonResponse({"ok": True})


@news_user_required
@require_POST
@guard_article_write
def note_create(request, pk):
    article = get_object_or_404(articles_for(request), pk=pk)
    form = NewsNoteForm(request.POST)
    if form.is_valid():
        note = form.save(commit=False)
        note.article = article
        note.author = request.user
        note.save()
        messages.success(request, "Примітку додано.")
    else:
        messages.error(request, "Примітка не може бути порожньою.")
    return redirect(route_for(request, "article_edit"), pk=article.pk)


def process_bulk_ai_articles(article_ids, user, progress_callback=None, browser_article_texts=None, kind=UserNews.MAIN):
    editable_fields = ("title", "sentence_summary", "paragraph_summary", "country", "event_time")
    if kind == UserNews.PRESENTATIONS:
        editable_fields = ("title", "paragraph_summary", "event_time")
    browser_article_texts = browser_article_texts or {}
    queryset = UserNews.objects.filter(journal_kind=kind, pk__in=article_ids).order_by("pk")
    total = queryset.count()
    current = processed_count = updated_count = skipped_count = error_count = 0
    error_details = []

    def add_error_detail(article, error):
        message = str(error).strip() or error.__class__.__name__
        error_details.append(
            {
                "article_id": article.pk,
                "title": str(article.title or "")[:160],
                "error": message[:500],
            }
        )

    def report_progress():
        if progress_callback:
            progress_callback(
                {
                    "total": total,
                    "current": current,
                    "processed": processed_count,
                    "updated": updated_count,
                    "skipped": skipped_count,
                    "errors": error_count,
                    "error_details": error_details,
                }
            )

    for article in queryset.iterator(chunk_size=100):
        current += 1
        if article.is_editing_locked or lock_message(article, user):
            skipped_count += 1
            report_progress()
            continue
        try:
            generated_fields, _event_time_warning = process_news_fields(
                str(article.original_url or "").strip(),
                str(article.country or "").strip(),
                str(article.title or "").strip(),
                str(article.sentence_summary or "").strip(),
                str(article.paragraph_summary or "").strip(),
                str(article.event_time or "").strip(),
                article_text=browser_article_texts.get(article.pk, ""),
                **({"presentation": True} if kind == UserNews.PRESENTATIONS else {}),
            )
        except (ValidationError, SourceFetchError, SyntaxControlError) as error:
            error_count += 1
            add_error_detail(article, error)
            report_progress()
            continue
        except Exception as error:
            logger.exception("Unexpected error while bulk processing news article %s", article.pk)
            error_count += 1
            add_error_detail(article, error)
            report_progress()
            continue

        update_fields = []
        for field_name in editable_fields:
            value = generated_fields.get(field_name)
            if value and not str(getattr(article, field_name) or "").strip():
                setattr(article, field_name, value)
                update_fields.append(field_name)
        processed_count += 1
        if update_fields:
            article.updated_by = user
            update_fields.extend(["updated_by", "updated_at"])
            article.save(update_fields=update_fields)
            updated_count += 1
        report_progress()

    return {
        "total": total,
        "current": current,
        "processed": processed_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "errors": error_count,
        "error_details": error_details,
    }


def normalized_browser_article_url(value):
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port == (443 if parsed.scheme.lower() == "https" else 80):
        port = None
    return (
        parsed.scheme.lower(),
        parsed.hostname.lower(),
        port,
        parsed.path or "/",
        parsed.query,
    )


def parse_bulk_ai_browser_texts(raw_value, articles):
    if not raw_value:
        return {}
    if len(raw_value.encode("utf-8")) > 1_500_000:
        raise ValidationError("Передані тексти статей завеликі. Імпортуйте менше новин за раз.")
    try:
        payload = json.loads(raw_value)
    except (TypeError, ValueError) as error:
        raise ValidationError("Не вдалося прочитати імпортовані тексти статей.") from error
    if not isinstance(payload, dict):
        raise ValidationError("Невірний формат імпортованих текстів статей.")

    articles_by_id = {str(article.pk): article for article in articles}
    result = {}
    for article_id, entry in payload.items():
        article = articles_by_id.get(str(article_id))
        if article is None or not isinstance(entry, dict):
            raise ValidationError("Імпортований текст не відповідає вибраній новині.")
        article_url = normalized_browser_article_url(article.original_url)
        imported_url = normalized_browser_article_url(entry.get("url"))
        article_text = str(entry.get("text") or "").strip()
        if not article_url or imported_url != article_url:
            raise ValidationError("URL імпортованого тексту не відповідає посиланню новини.")
        if len(article_text) > 50_000:
            raise ValidationError("Текст однієї статті перевищує дозволений розмір.")
        if len(article_text.split()) < 20:
            raise ValidationError("Імпортований текст статті закороткий для обробки.")
        result[article.pk] = article_text
    return result


@news_user_required
@require_POST
@transaction.atomic
def bulk_action(request):
    selected_ids = request.POST.getlist("selected_articles")
    action = request.POST.get("action", "")
    articles = articles_for(request).filter(pk__in=selected_ids)
    locked_articles = list(articles.select_for_update(of=("self",)).select_related("editing_user").order_by("pk"))
    blocked_ids = [article.pk for article in locked_articles if lock_message(article, request.user)]
    if blocked_ids:
        messages.warning(request, f"Пропущено відкритих іншими користувачами новин: {len(blocked_ids)}.")
        articles = articles.exclude(pk__in=blocked_ids)
    selected_count = articles.count()
    is_ai_ajax = (
        action == "ai_process"
        and request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )
    if not selected_count:
        if is_ai_ajax:
            return JsonResponse({"ok": False, "error": "Оберіть хоча б одну новину."}, status=400)
        messages.warning(request, "Оберіть хоча б одну новину.")
    elif action == "copy_to_presentations" and journal_kind(request) == UserNews.MAIN:
        copied = existed = errors = 0
        for article in articles.order_by("sort_order", "-created_at", "-id"):
            try:
                if copy_to_presentations(article, request.user) is None:
                    existed += 1
                else:
                    copied += 1
            except Exception:
                errors += 1
                logger.exception("Could not copy news article %s to presentations", article.pk)
        messages.success(request, f"Скопійовано до журналу презентацій: {copied}. Уже існували: {existed}.")
        if errors:
            messages.warning(request, f"Не вдалося скопіювати новин: {errors}.")
    elif action == "delete":
        articles.delete()
        messages.success(request, f"Видалено новин: {selected_count}.")
    elif action == "lock":
        updated_count = articles.filter(is_editing_locked=False).update(
            is_editing_locked=True,
            locked_by=request.user,
            locked_at=timezone.now(),
        )
        messages.success(request, f"Заблоковано новин: {updated_count}.")
    elif action == "unlock":
        updated_count = articles.filter(is_editing_locked=True).update(
            is_editing_locked=False,
            locked_by=None,
            locked_at=None,
        )
        messages.success(request, f"Розблоковано новин: {updated_count}.")
    elif action == "move_to_current_time":
        target_time = timezone.now()
        movable_articles = articles.filter(is_editing_locked=False)
        moved_count = movable_articles.update(
            created_at=target_time,
            updated_at=timezone.now(),
            updated_by=request.user,
        )
        skipped_count = selected_count - moved_count
        if moved_count:
            messages.success(
                request,
                f"Перенесено новин на {timezone.localtime(target_time):%d.%m.%Y %H:%M}: {moved_count}.",
            )
        if skipped_count:
            messages.warning(request, f"Пропущено заблокованих новин: {skipped_count}.")
    elif action == "ai_process":
        article_ids = list(articles.values_list("pk", flat=True))
        try:
            browser_article_texts = parse_bulk_ai_browser_texts(
                request.POST.get("browser_article_texts", ""),
                list(articles.only("pk", "original_url")),
            )
        except ValidationError as error:
            if is_ai_ajax:
                return JsonResponse(
                    {"ok": False, "error": "; ".join(error.messages)},
                    status=400,
                )
            messages.error(request, "; ".join(error.messages))
            return redirect(route_for(request, "journal"))

        result = process_bulk_ai_articles(
            article_ids,
            request.user,
            browser_article_texts=browser_article_texts,
            **({"kind": UserNews.PRESENTATIONS} if journal_kind(request) == UserNews.PRESENTATIONS else {}),
        )
        if is_ai_ajax:
            return JsonResponse({"ok": True, "result": result})
        if result["processed"]:
            messages.success(
                request,
                f"Оброблено ШІ новин: {result['processed']}. Оновлено: {result['updated']}.",
            )
        if result["skipped"]:
            messages.warning(request, f"Пропущено заблокованих новин: {result['skipped']}.")
        if result["errors"]:
            messages.warning(request, f"Не вдалося обробити ШІ новин: {result['errors']}.")
    else:
        messages.error(request, "Невідома дія з новинами.")

    return redirect(route_for(request, "journal"))


@news_user_required
@require_POST
def presentation_export(request):
    selected_ids = request.POST.getlist("selected_articles")
    search_query, _, selected_date = journal_filter_from_request(request)
    articles = list(journal_articles_for_filters(search_query, selected_date, kind=UserNews.PRESENTATIONS).filter(pk__in=selected_ids))
    if not articles:
        messages.warning(request, "Виберіть новини для презентації.")
        return redirect("news:presentation_journal")
    try:
        presentation = build_selected_short_descriptions_presentation(articles, presentation_journal=True)
    except ImportError:
        messages.error(request, "Для формування презентації потрібно встановити python-pptx.")
        return redirect("news:presentation_journal")
    response = HttpResponse(presentation.getvalue(), content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")
    response["Content-Disposition"] = content_disposition_header(True, f"presentation_news_{timezone.localdate().isoformat()}.pptx")
    return response


@news_user_required
@require_POST
def rss_transfer_to_presentations(request):
    ids = request.POST.getlist("rss_item_ids")
    if not ids:
        return rss_error("Виберіть новини.")
    created = existed = errors = 0
    transferred = []
    for item in RSSNewsItem.objects.filter(pk__in=ids).order_by("pk"):
        try:
            article = copy_to_presentations(item, request.user)
            if article is None:
                existed += 1
            else:
                created += 1
                transferred.append(item.pk)
        except Exception:
            errors += 1
            logger.exception("Could not copy RSS item %s to presentations", item.pk)
    RSSNewsItem.objects.filter(pk__in=transferred).update(is_selected=False)
    return JsonResponse({"ok": True, "created": created, "existed": existed, "errors": errors, "transferred_ids": transferred})
