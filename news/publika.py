import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from news.models import RSSNewsItem, RSSSource
from news.rss import delete_rss_cache_for_sources
from news.source import SourceFetchError, fetch_article_page


logger = logging.getLogger(__name__)

PUBLIKA_SOURCE_NAME = "publika.ua"
PUBLIKA_SITE_URL = "https://www.publika.ua/"
PUBLIKA_FEED_URL = "https://www.publika.ua/"
PUBLIKA_IMPORT_LIMIT = int(getattr(settings, "NEWS_PUBLIKA_IMPORT_LIMIT", 100))
PUBLIKA_MAX_BYTES = int(getattr(settings, "NEWS_PUBLIKA_MAX_BYTES", 1_500_000))

UKRAINIAN_MONTHS = {
    "січня": 1,
    "лютого": 2,
    "березня": 3,
    "квітня": 4,
    "травня": 5,
    "червня": 6,
    "липня": 7,
    "серпня": 8,
    "вересня": 9,
    "жовтня": 10,
    "листопада": 11,
    "грудня": 12,
}


@dataclass
class PublikaNewsCandidate:
    title: str
    description: str
    original_url: str
    image_url: str
    published_at: object


def clean_text(value):
    return " ".join(str(value or "").split())


def parse_publika_time(title_value="", visible_value=""):
    current_now = timezone.localtime(timezone.now())
    value = clean_text(title_value).casefold()
    match = re.search(
        r"(\d{1,2})\s+([а-яіїєґ]+)\s+(\d{4}).*?(\d{1,2}):(\d{2})",
        value,
        re.IGNORECASE,
    )
    if match:
        day = int(match.group(1))
        month = UKRAINIAN_MONTHS.get(match.group(2))
        year = int(match.group(3))
        hour = int(match.group(4))
        minute = int(match.group(5))
        if month:
            return timezone.make_aware(
                datetime(year, month, day, hour, minute),
                timezone.get_current_timezone(),
            )

    match = re.match(r"^(\d{1,2}):(\d{2})$", clean_text(visible_value))
    if not match:
        return current_now
    published = current_now.replace(
        hour=int(match.group(1)),
        minute=int(match.group(2)),
        second=0,
        microsecond=0,
    )
    if published > current_now + timedelta(hours=1):
        published -= timedelta(days=1)
    return published


def extract_css_url(style_value):
    match = re.search(r"url\((['\"]?)(.*?)\1\)", str(style_value or ""), re.IGNORECASE)
    return match.group(2).strip() if match else ""


class PublikaListParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.items = []
        self.current = None
        self.div_depth = 0
        self.capture = ""
        self.capture_parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = dict(attrs)
        classes = set(str(attributes.get("class", "")).split())
        if tag == "div" and "ag-container-news" in classes and not self.current:
            self.current = {
                "title": "",
                "description": "",
                "url": "",
                "image_url": "",
                "time_title": "",
                "time_visible": "",
            }
            self.div_depth = 1
            return
        if not self.current:
            return
        if tag == "div":
            self.div_depth += 1
            if "ag-image" in classes and not self.current["image_url"]:
                self.current["image_url"] = urljoin(
                    self.base_url,
                    extract_css_url(attributes.get("style", "")),
                )
        elif tag == "a" and "ag-title-news" in classes:
            self.capture = "title"
            self.capture_parts = []
        elif tag == "a" and "news-view-link" in classes and not self.current["url"]:
            self.current["url"] = urljoin(self.base_url, attributes.get("href", ""))
        elif tag == "span":
            if "rssnews-description" in classes:
                self.capture = "description"
                self.capture_parts = []
            elif attributes.get("title") and not self.current["time_title"]:
                self.current["time_title"] = attributes.get("title", "")
                self.capture = "time"
                self.capture_parts = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.current and self.capture and tag in {"a", "span"}:
            text = clean_text(" ".join(self.capture_parts))
            if self.capture == "title":
                self.current["title"] = text
            elif self.capture == "description":
                self.current["description"] = text
            elif self.capture == "time":
                self.current["time_visible"] = text
            self.capture = ""
            self.capture_parts = []
        if self.current and tag == "div":
            self.div_depth -= 1
            if self.div_depth <= 0:
                if self.current["title"] and self.current["url"]:
                    self.items.append(self.current)
                self.current = None
                self.div_depth = 0

    def handle_data(self, data):
        if self.current and self.capture:
            self.capture_parts.append(data)


def fetch_publika_html():
    page_url, content_type, page_text = fetch_article_page(
        PUBLIKA_FEED_URL,
        max_size=PUBLIKA_MAX_BYTES,
    )
    hostname = urlsplit(page_url).hostname or ""
    if hostname not in {"www.publika.ua", "publika.ua"}:
        raise SourceFetchError("publika.ua виконав перенаправлення за межі сайту.")
    if "text/html" not in content_type:
        raise SourceFetchError("publika.ua повернув не HTML-сторінку.")
    return page_text


def parse_publika_news_list(page_text, limit=PUBLIKA_IMPORT_LIMIT):
    parser = PublikaListParser(PUBLIKA_FEED_URL)
    parser.feed(str(page_text or ""))
    candidates = []
    seen_urls = set()
    for item in parser.items:
        url = str(item.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        candidates.append(
            PublikaNewsCandidate(
                title=clean_text(item.get("title")),
                description=clean_text(item.get("description")),
                original_url=url,
                image_url=str(item.get("image_url") or "").strip(),
                published_at=parse_publika_time(
                    item.get("time_title"),
                    item.get("time_visible"),
                ),
            )
        )
        if limit and len(candidates) >= limit:
            break
    return candidates


def get_or_create_publika_source():
    source, _created = RSSSource.objects.get_or_create(
        feed_url=PUBLIKA_FEED_URL,
        defaults={
            "name": PUBLIKA_SOURCE_NAME,
            "site_url": PUBLIKA_SITE_URL,
            "is_active": True,
        },
    )
    changed = False
    if source.name != PUBLIKA_SOURCE_NAME:
        source.name = PUBLIKA_SOURCE_NAME
        changed = True
    if source.site_url != PUBLIKA_SITE_URL:
        source.site_url = PUBLIKA_SITE_URL
        changed = True
    if changed:
        source.save(update_fields=("name", "site_url", "updated_at"))
    return source


def publika_item_uid(source, candidate):
    raw_key = f"{source.pk}|{candidate.original_url.strip()}"
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def is_duplicate(source, candidate, uid):
    if candidate.original_url and RSSNewsItem.objects.filter(link=candidate.original_url).exists():
        return True
    if RSSNewsItem.objects.filter(item_uid=uid).exists():
        return True
    return RSSNewsItem.objects.filter(
        source=source,
        title__iexact=candidate.title,
        published_at__date=candidate.published_at.date() if candidate.published_at else None,
    ).exists()


def import_publika_news(limit=PUBLIKA_IMPORT_LIMIT, progress_callback=None):
    source = get_or_create_publika_source()
    limit = max(1, min(int(limit or PUBLIKA_IMPORT_LIMIT), PUBLIKA_IMPORT_LIMIT))
    if progress_callback:
        progress_callback("start", 0, 0, "Читається publika.ua...")
    page_text = fetch_publika_html()
    candidates = parse_publika_news_list(page_text, limit=limit)
    if progress_callback:
        progress_callback("list", 0, len(candidates), f"publika.ua: знайдено новин: {len(candidates)}")

    added = 0
    duplicates = 0
    for index, candidate in enumerate(candidates, start=1):
        if progress_callback:
            progress_callback("item", index - 1, len(candidates), f"publika.ua: оброблено {index - 1} із {len(candidates)}")
        uid = publika_item_uid(source, candidate)
        if is_duplicate(source, candidate, uid):
            duplicates += 1
            continue
        with transaction.atomic():
            if is_duplicate(source, candidate, uid):
                duplicates += 1
                continue
            RSSNewsItem.objects.create(
                source=source,
                item_uid=uid,
                title=candidate.title[:500] or "Без заголовка",
                description=candidate.description,
                link=candidate.original_url[:2000],
                image_url=candidate.image_url[:2000],
                published_at=candidate.published_at,
            )
            added += 1
        if progress_callback:
            progress_callback("item", index, len(candidates), f"publika.ua: оброблено {index} із {len(candidates)}")

    source.last_fetch_at = timezone.now()
    source.last_fetch_status = "ok"
    source.last_fetch_error = ""
    source.last_scan_new_count = added
    source.save(
        update_fields=(
            "last_fetch_at",
            "last_fetch_status",
            "last_fetch_error",
            "last_scan_new_count",
            "updated_at",
        )
    )
    delete_rss_cache_for_sources([source.pk])
    logger.info(
        "Imported publika.ua news",
        extra={
            "source_id": source.pk,
            "fetched": len(candidates),
            "added": added,
            "duplicates": duplicates,
        },
    )
    return {
        "ok": True,
        "success": True,
        "source_id": source.pk,
        "fetched": len(candidates),
        "added": added,
        "duplicates": duplicates,
        "source_counts": {str(source.pk): added},
    }
