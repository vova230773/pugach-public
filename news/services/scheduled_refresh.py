"""Server-side entry points; RSS and Telegram can run independently."""
import logging
import uuid

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)


def refresh_rss():
    from news.views import (
        RSS_AUTO_REFRESH_LAST_KEY, RSS_REFRESH_LOCK_KEY, RSS_REFRESH_LOCK_TTL,
        RSS_REFRESH_STATUS_TTL, existing_rss_refresh_status, refresh_next_time,
        run_news_sources_refresh_job, release_rss_refresh_lock,
    )

    started_at = timezone.now()
    token = uuid.uuid4().hex
    lock = {"token": token, "type": "scheduled", "started_at": started_at.isoformat()}
    if not cache.add(RSS_REFRESH_LOCK_KEY, lock, RSS_REFRESH_LOCK_TTL):
        return {"state": "busy", "message": existing_rss_refresh_status().get("message", "RSS refresh already running.")}
    try:
        cache.set(RSS_AUTO_REFRESH_LAST_KEY, started_at.isoformat(), RSS_REFRESH_STATUS_TTL)
        result = run_news_sources_refresh_job(
            include_ukrnet=False, lock_token=token, last_refresh_at=started_at,
            next_refresh_at=refresh_next_time(started_at),
        )
        return {
            **result, "state": "done" if result.get("ok") else "error",
            "message": (
                f"RSS refreshed. Added: {result.get('added', 0)}. "
                f"Old unselected deleted: {result.get('old_deleted', 0)}."
            ) if result.get("ok") else "RSS refresh failed.",
        }
    finally:
        release_rss_refresh_lock(token)


def refresh_scheduled_sources(source="all"):
    if source not in {"all", "rss", "telegram"}:
        raise ValueError("Unknown news source type.")
    if not getattr(settings, "NEWS_SOURCES_PARSING_ENABLED", True):
        return {source: {"state": "disabled", "message": "News source parsing is disabled."}}
    results = {}
    for kind in (("rss", "telegram") if source == "all" else (source,)):
        try:
            if kind == "rss":
                results[kind] = refresh_rss()
            else:
                from news.telegram import run_telegram_refresh
                results[kind] = run_telegram_refresh()
        except Exception:
            logger.exception("Scheduled %s refresh failed", kind)
            results[kind] = {"state": "error", "message": f"Scheduled {kind} refresh failed; see service journal."}
    return results
