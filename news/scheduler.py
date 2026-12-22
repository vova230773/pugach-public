import logging
import os
import sys
import threading

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone


logger = logging.getLogger(__name__)

_scheduler_lock = threading.Lock()
_scheduler_thread = None
_scheduler_stop_event = None


def scheduler_is_enabled():
    return bool(getattr(settings, "NEWS_RSS_SCHEDULER_ENABLED", True))


def should_start_scheduler(argv=None, environ=None):
    argv = list(argv or sys.argv)
    environ = environ or os.environ
    if not scheduler_is_enabled():
        return False
    command = argv[1] if len(argv) > 1 else ""
    if command in {
        "test",
        "migrate",
        "makemigrations",
        "collectstatic",
        "check",
        "shell",
        "dbshell",
        "createsuperuser",
        "loaddata",
        "dumpdata",
        "refresh_news_sources",
    }:
        return False
    if command == "runserver" and environ.get("RUN_MAIN") != "true":
        return False
    return True


def seconds_until_next_scan():
    from news.views import (
        RSS_AUTO_REFRESH_INTERVAL_SECONDS,
        RSS_AUTO_REFRESH_LAST_KEY,
        parse_cached_datetime,
        refresh_next_time,
    )

    last_started_at = parse_cached_datetime(cache.get(RSS_AUTO_REFRESH_LAST_KEY))
    if not last_started_at:
        return 0
    return max(0, int((refresh_next_time(last_started_at) - timezone.now()).total_seconds()))


def run_scheduler_loop(stop_event):
    from news.views import RSS_AUTO_REFRESH_INTERVAL_SECONDS, start_news_sources_refresh

    startup_delay = int(getattr(settings, "NEWS_RSS_SCHEDULER_START_DELAY_SECONDS", 5))
    if startup_delay > 0 and stop_event.wait(startup_delay):
        return

    while not stop_event.is_set():
        try:
            wait_seconds = seconds_until_next_scan()
            if wait_seconds <= 0:
                started, status = start_news_sources_refresh()
                logger.info(
                    "News background scan checked",
                    extra={
                        "started": started,
                        "state": status.get("state"),
                        "message": status.get("message"),
                    },
                )
                wait_seconds = RSS_AUTO_REFRESH_INTERVAL_SECONDS
            stop_event.wait(max(1, min(wait_seconds, RSS_AUTO_REFRESH_INTERVAL_SECONDS)))
        except Exception:
            logger.exception("News background scanner failed")
            stop_event.wait(60)


def start_news_scheduler():
    global _scheduler_thread, _scheduler_stop_event
    if not should_start_scheduler():
        return False

    with _scheduler_lock:
        if _scheduler_thread and _scheduler_thread.is_alive():
            return False
        _scheduler_stop_event = threading.Event()
        _scheduler_thread = threading.Thread(
            target=run_scheduler_loop,
            args=(_scheduler_stop_event,),
            name="news-rss-scheduler",
            daemon=True,
        )
        _scheduler_thread.start()
        logger.info("News background scheduler started")
        return True


def stop_news_scheduler():
    global _scheduler_thread, _scheduler_stop_event
    with _scheduler_lock:
        if _scheduler_stop_event:
            _scheduler_stop_event.set()
        _scheduler_thread = None
        _scheduler_stop_event = None
