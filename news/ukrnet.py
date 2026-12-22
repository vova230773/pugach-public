import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from news.models import RSSNewsItem, RSSSource
from news.rss import delete_rss_cache_for_sources
from news.source import SourceFetchError, fetch_article_details, fetch_article_page


logger = logging.getLogger(__name__)

UKRNET_SOURCE_NAME = "UKR.NET"
UKRNET_SITE_URL = "https://www.ukr.net/"
UKRNET_FEED_URL = "https://www.ukr.net/news/main.html"
UKRNET_IMPORT_LIMIT = int(getattr(settings, "NEWS_UKRNET_IMPORT_LIMIT", 100))
UKRNET_MAX_BYTES = int(getattr(settings, "NEWS_UKRNET_MAX_BYTES", 1_500_000))
UKRNET_CLUSTER_ITEM_LIMIT = 2


@dataclass
class UkrNetNewsCandidate:
    title: str
    original_url: str
    original_source_name: str
    published_at: object


@dataclass
class UkrNetClusterArticle:
    title: str
    original_url: str
    original_source_name: str


class UkrNetListParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.items = []
        self.section_depth = 0
        self.current = None
        self.capture = ""
        self.capture_parts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = dict(attrs)
        classes = set(str(attributes.get("class", "")).split())
        if tag == "section" and "im" in classes:
            self.section_depth = 1
            self.current = {
                "title": "",
                "url": "",
                "source": "",
                "time": "",
            }
            return
        if not self.current:
            return
        if tag == "section":
            self.section_depth += 1
        if tag == "time" and "im-tm" in classes:
            self.capture = "time"
            self.capture_parts = []
        elif tag == "a" and "im-tl_a" in classes:
            self.current["url"] = urljoin(self.base_url, attributes.get("href", ""))
            self.capture = "title"
            self.capture_parts = []
        elif tag == "a" and "im-pr_a" in classes:
            self.capture = "source"
            self.capture_parts = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.current and self.capture and tag in {"a", "time"}:
            text = " ".join(" ".join(self.capture_parts).split())
            if self.capture == "title":
                self.current["title"] = text
            elif self.capture == "source":
                self.current["source"] = text.strip("() ")
            elif self.capture == "time":
                self.current["time"] = text
            self.capture = ""
            self.capture_parts = []
        if self.current and tag == "section":
            self.section_depth -= 1
            if self.section_depth <= 0:
                if self.current["title"] and self.current["url"]:
                    self.items.append(self.current)
                self.current = None
                self.section_depth = 0

    def handle_data(self, data):
        if self.current and self.capture:
            self.capture_parts.append(data)


class UkrNetClusterParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.first_news_url = ""
        self.first_external_url = ""
        self.items = []
        self.capture = ""
        self.capture_parts = []
        self.current_url = ""
        self.pending_source = ""

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        attributes = dict(attrs)
        classes = set(str(attributes.get("class", "")).split())
        if "im-pr_a" in classes:
            self.capture = "source"
            self.capture_parts = []
            return
        href = str(attributes.get("href") or "").strip()
        if not href:
            return
        resolved_url = urljoin(self.base_url, href)
        if not is_external_resource_url(resolved_url):
            return
        if not self.first_external_url:
            self.first_external_url = resolved_url
        if "im-tl_a" in classes and not self.first_news_url:
            self.first_news_url = resolved_url
        if "im-tl_a" in classes:
            self.current_url = resolved_url
            self.capture = "title"
            self.capture_parts = []

    def handle_endtag(self, tag):
        if tag.lower() != "a" or not self.capture:
            return
        text = " ".join(" ".join(self.capture_parts).split())
        if self.capture == "title" and self.current_url:
            self.items.append(
                UkrNetClusterArticle(
                    title=text,
                    original_url=self.current_url,
                    original_source_name=self.pending_source,
                )
            )
        elif self.capture == "source":
            source_name = text.strip("() ")
            if self.items and not self.items[-1].original_source_name:
                self.items[-1].original_source_name = source_name
            else:
                self.pending_source = source_name
        self.capture = ""
        self.capture_parts = []
        self.current_url = ""

    def handle_data(self, data):
        if self.capture:
            self.capture_parts.append(data)


def parse_keywords(value):
    return [keyword.strip().casefold() for keyword in str(value or "").split(",") if keyword.strip()]


def keyword_matches(title, text, keywords):
    if not keywords:
        return True
    haystack = f"{title or ''}\n{text or ''}".casefold()
    return any(keyword in haystack for keyword in keywords)


def parse_ukrnet_time(value):
    current_now = timezone.localtime(timezone.now())
    match = re.match(r"^(\d{1,2}):(\d{2})$", str(value or "").strip())
    if not match:
        return current_now
    hour = int(match.group(1))
    minute = int(match.group(2))
    published = current_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if published > current_now + timedelta(hours=1):
        published -= timedelta(days=1)
    return published


def fetch_ukrnet_html():
    page_url, content_type, page_text = fetch_article_page(UKRNET_FEED_URL, max_size=UKRNET_MAX_BYTES)
    hostname = urlsplit(page_url).hostname or ""
    if hostname not in {"www.ukr.net", "ukr.net"}:
        raise SourceFetchError("UKR.NET виконав перенаправлення за межі сайту.")
    if "text/html" not in content_type:
        raise SourceFetchError("UKR.NET повернув не HTML-сторінку.")
    return page_text


def parse_ukrnet_news_list(page_text, limit=UKRNET_IMPORT_LIMIT):
    parser = UkrNetListParser(UKRNET_FEED_URL)
    parser.feed(page_text)
    candidates = []
    seen_urls = set()
    for item in parser.items:
        url = str(item.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        candidates.append(
            UkrNetNewsCandidate(
                title=str(item.get("title") or "").strip(),
                original_url=url,
                original_source_name=str(item.get("source") or "").strip(),
                published_at=parse_ukrnet_time(item.get("time")),
            )
        )
        if limit and len(candidates) >= limit:
            break
    return candidates


def is_ukrnet_cluster_url(url):
    parsed = urlsplit(str(url or ""))
    return parsed.hostname in {"www.ukr.net", "ukr.net"} and parsed.path.startswith("/cluster/")


def is_external_resource_url(url):
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    return parsed.hostname not in {"www.ukr.net", "ukr.net"}


def extract_ukrnet_cluster_list_url(page_text, base_url=UKRNET_FEED_URL):
    parser = UkrNetClusterParser(base_url)
    parser.feed(str(page_text or ""))
    return parser.first_news_url or parser.first_external_url


def extract_ukrnet_cluster_items(page_text, base_url=UKRNET_FEED_URL, limit=UKRNET_CLUSTER_ITEM_LIMIT):
    parser = UkrNetClusterParser(base_url)
    parser.feed(str(page_text or ""))
    items = []
    seen_urls = set()
    for item in parser.items:
        url = str(item.original_url or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        items.append(item)
        if limit and len(items) >= limit:
            break
    return items


def extract_ukrnet_cluster_link_original(page_text):
    match = re.search(r'"link_original"\s*:\s*(".*?")', str(page_text or ""), re.DOTALL)
    if not match:
        return ""
    try:
        original_url = json.loads(match.group(1))
    except (TypeError, ValueError):
        return ""
    return original_url if is_external_resource_url(original_url) else ""


def extract_ukrnet_cluster_original_url(page_text, base_url=UKRNET_FEED_URL):
    return extract_ukrnet_cluster_list_url(page_text, base_url=base_url) or extract_ukrnet_cluster_link_original(page_text)


def resolve_original_url(candidate_url):
    if not is_ukrnet_cluster_url(candidate_url):
        return candidate_url
    try:
        page_url, _content_type, page_text = fetch_article_page(candidate_url, max_size=UKRNET_MAX_BYTES)
    except SourceFetchError:
        logger.exception("Failed to resolve UKR.NET cluster URL", extra={"url": candidate_url})
        return candidate_url
    original_url = extract_ukrnet_cluster_original_url(page_text, base_url=page_url)
    return original_url or candidate_url


def expand_ukrnet_candidate(candidate):
    if not is_ukrnet_cluster_url(candidate.original_url):
        return [candidate]
    try:
        page_url, _content_type, page_text = fetch_article_page(candidate.original_url, max_size=UKRNET_MAX_BYTES)
    except SourceFetchError:
        logger.exception("Failed to expand UKR.NET cluster URL", extra={"url": candidate.original_url})
        return [candidate]

    cluster_items = extract_ukrnet_cluster_items(page_text, base_url=page_url)
    if cluster_items:
        return [
            UkrNetNewsCandidate(
                title=item.title or candidate.title,
                original_url=item.original_url,
                original_source_name=item.original_source_name or candidate.original_source_name,
                published_at=candidate.published_at,
            )
            for item in cluster_items
        ]

    fallback_url = extract_ukrnet_cluster_link_original(page_text)
    if fallback_url:
        return [
            UkrNetNewsCandidate(
                title=candidate.title,
                original_url=fallback_url,
                original_source_name=candidate.original_source_name,
                published_at=candidate.published_at,
            )
        ]
    return [candidate]


def short_ukrnet_description(value, limit=1000):
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    shortened = text[:limit].rsplit(" ", 1)[0].strip()
    return f"{shortened or text[:limit]}..."


def ukrnet_item_uid(source, candidate, final_url):
    if final_url:
        raw_key = f"{source.pk}|{final_url.strip()}"
    else:
        published = candidate.published_at.isoformat() if candidate.published_at else ""
        raw_key = f"{source.pk}|{candidate.title}|{published}|{candidate.original_source_name}"
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def is_duplicate(source, candidate, final_url, uid):
    if final_url and RSSNewsItem.objects.filter(link=final_url).exists():
        return True
    if RSSNewsItem.objects.filter(item_uid=uid).exists():
        return True
    if not final_url:
        published_date = candidate.published_at.date() if candidate.published_at else None
        queryset = RSSNewsItem.objects.filter(
            source=source,
            title__iexact=candidate.title,
            original_source_name__iexact=candidate.original_source_name,
        )
        if published_date:
            queryset = queryset.filter(published_at__date=published_date)
        return queryset.exists()
    return False


def get_or_create_ukrnet_source():
    source, _created = RSSSource.objects.get_or_create(
        feed_url=UKRNET_FEED_URL,
        defaults={
            "name": UKRNET_SOURCE_NAME,
            "site_url": UKRNET_SITE_URL,
            "is_active": True,
        },
    )
    changed = False
    if source.name != UKRNET_SOURCE_NAME:
        source.name = UKRNET_SOURCE_NAME
        changed = True
    if source.site_url != UKRNET_SITE_URL:
        source.site_url = UKRNET_SITE_URL
        changed = True
    if changed:
        source.save(update_fields=("name", "site_url", "updated_at"))
    return source


def import_ukrnet_news(keywords_value="", limit=UKRNET_IMPORT_LIMIT, progress_callback=None):
    source = get_or_create_ukrnet_source()
    limit = max(1, min(int(limit or UKRNET_IMPORT_LIMIT), UKRNET_IMPORT_LIMIT))
    if progress_callback:
        progress_callback("start", 0, 0, "Читається UKR.NET...")
    page_text = fetch_ukrnet_html()
    candidates = parse_ukrnet_news_list(page_text, limit=limit)
    if progress_callback:
        progress_callback("list", 0, len(candidates), f"UKR.NET: знайдено новин для парсингу: {len(candidates)}")
    expanded_candidates = []
    for index, candidate in enumerate(candidates, start=1):
        if progress_callback:
            progress_callback("cluster", len(expanded_candidates), len(candidates), f"UKR.NET: розбір новини {index} із {len(candidates)}")
        expanded_candidates.extend(expand_ukrnet_candidate(candidate))
    if progress_callback:
        progress_callback("list", 0, len(expanded_candidates), f"UKR.NET: знайдено статей для парсингу: {len(expanded_candidates)}")
    added = 0
    duplicates = 0
    failed = 0
    filtered = 0

    for index, candidate in enumerate(expanded_candidates, start=1):
        if progress_callback:
            progress_callback("item", index - 1, len(expanded_candidates), f"UKR.NET: парсинг статті {index} із {len(expanded_candidates)}")
        final_url = candidate.original_url
        uid = ukrnet_item_uid(source, candidate, final_url)
        if is_duplicate(source, candidate, final_url, uid):
            duplicates += 1
            if progress_callback:
                progress_callback("item", index, len(expanded_candidates), f"UKR.NET: оброблено {index} із {len(expanded_candidates)}")
            continue

        details = {"title": "", "text": "", "image_url": "", "published_at": ""}
        try:
            details = fetch_article_details(final_url)
        except SourceFetchError:
            failed += 1
            logger.exception("Failed to fetch UKR.NET article details", extra={"url": final_url})

        full_text = str(details.get("text") or "").strip()
        title = candidate.title or str(details.get("title") or "").strip() or "Без заголовка"

        with transaction.atomic():
            if is_duplicate(source, candidate, final_url, uid):
                duplicates += 1
                if progress_callback:
                    progress_callback("item", index, len(expanded_candidates), f"UKR.NET: оброблено {index} із {len(expanded_candidates)}")
                continue
            RSSNewsItem.objects.create(
                source=source,
                item_uid=uid,
                title=title[:500],
                description=short_ukrnet_description(full_text),
                link=final_url[:2000],
                original_source_name=candidate.original_source_name[:255],
                image_url=str(details.get("image_url") or "")[:2000],
                published_at=candidate.published_at,
            )
            added += 1
        if progress_callback:
            progress_callback("item", index, len(expanded_candidates), f"UKR.NET: оброблено {index} із {len(expanded_candidates)}")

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
        "Imported UKR.NET news",
        extra={
            "source_id": source.pk,
            "fetched": len(expanded_candidates),
            "added": added,
            "duplicates": duplicates,
            "failed": failed,
            "filtered": filtered,
        },
    )
    return {
        "ok": True,
        "success": True,
        "source_id": source.pk,
        "fetched": len(expanded_candidates),
        "added": added,
        "duplicates": duplicates,
        "failed": failed,
        "filtered": filtered,
        "source_counts": {str(source.pk): added},
    }
