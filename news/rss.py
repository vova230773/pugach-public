import hashlib
import html
import ipaddress
import logging
import socket
import urllib.request
from dataclasses import dataclass
from datetime import timedelta, timezone as datetime_timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from xml.etree import ElementTree

from django.conf import settings
from django.core.cache import cache
from django.template.defaultfilters import striptags
from django.utils import timezone


logger = logging.getLogger(__name__)

RSS_CACHE_TTL = int(getattr(settings, "NEWS_RSS_CACHE_TTL", 600))
RSS_HTTP_TIMEOUT = int(getattr(settings, "NEWS_RSS_HTTP_TIMEOUT", 10))
RSS_ITEM_LIMIT = int(getattr(settings, "NEWS_RSS_ITEM_LIMIT", 50))
RSS_MAX_BYTES = int(getattr(settings, "NEWS_RSS_MAX_BYTES", 2_000_000))
RSS_PAGE_SIZE = int(getattr(settings, "NEWS_RSS_PAGE_SIZE", 125))
RSS_MAX_AGE_HOURS = int(getattr(settings, "NEWS_RSS_MAX_AGE_HOURS", 24))
RSS_REFRESH_MAX_AGE_HOURS = int(getattr(settings, "NEWS_RSS_REFRESH_MAX_AGE_HOURS", 24))
RSS_DEFAULT_KEYWORDS = list(
    getattr(
        settings,
        "RSS_DEFAULT_KEYWORDS",
        [
            "росія",
            "росия",
            "путін",
            "зеленський",
            "лавров",
            "пєсков",
            "корецький",
            "федоров",
            "нгу",
            "сбу",
            "єс",
            "польща",
            "кремль",
            "трамп",
            "сша",
            "білорусь",
            "лукашенко",
        ],
    )
)

PERIOD_CHOICES = (
    ("all", "Усі"),
    ("1h", "1 година"),
    ("3h", "3 години"),
    ("6h", "6 годин"),
    ("12h", "12 годин"),
    ("24h", "24 години"),
    ("3d", "3 доби"),
    ("7d", "7 діб"),
)
PERIOD_DELTAS = {
    "1h": timedelta(hours=1),
    "3h": timedelta(hours=3),
    "6h": timedelta(hours=6),
    "12h": timedelta(hours=12),
    "24h": timedelta(hours=24),
    "3d": timedelta(days=3),
    "7d": timedelta(days=7),
}


@dataclass
class RSSItem:
    source_id: int
    source_name: str
    title: str
    description: str
    link: str
    published_at: object
    image_url: str = ""
    original_source_name: str = ""

    @property
    def published_display(self):
        if not self.published_at:
            return "—"
        return timezone.localtime(self.published_at).strftime("%d.%m.%Y %H:%M")


def rss_fresh_threshold():
    return timezone.now() - timedelta(hours=RSS_MAX_AGE_HOURS)


def rss_refresh_threshold():
    return timezone.now() - timedelta(hours=RSS_REFRESH_MAX_AGE_HOURS)


def cache_key_for_source(source):
    digest = hashlib.sha256(str(source.feed_url).encode("utf-8")).hexdigest()[:24]
    return f"news:rss:{source.pk}:{digest}"


def source_payload(source):
    return {
        "id": source.pk,
        "name": source.name,
        "feed_url": source.feed_url,
        "site_url": source.site_url,
        "is_active": source.is_active,
        "last_fetch_status": source.last_fetch_status,
        "last_fetch_error": source.last_fetch_error,
        "last_scan_new_count": source.last_scan_new_count,
        "item_count": source.news_items.count(),
    }


def validate_public_feed_url(feed_url):
    parsed = urlparse(str(feed_url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("RSS URL має бути http або https.")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("RSS URL некоректний.")
    try:
        addresses = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("Не вдалося визначити адресу RSS URL.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("RSS URL веде на внутрішню або службову адресу.")
    return parsed.geturl()


def clean_html_text(value):
    return html.unescape(striptags(str(value or ""))).strip()


def child_text(element, names):
    for name in names:
        child = element.find(name)
        if child is not None and child.text:
            return child.text
    return ""


def atom_link(element):
    for child in element.findall("{http://www.w3.org/2005/Atom}link"):
        href = child.attrib.get("href", "")
        rel = child.attrib.get("rel", "alternate")
        if href and rel == "alternate":
            return href
    child = element.find("{http://www.w3.org/2005/Atom}link")
    return child.attrib.get("href", "") if child is not None else ""


def parse_datetime(value):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = timezone.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed.astimezone(datetime_timezone.utc)


def parse_rss_items(xml_bytes, source, limit=RSS_ITEM_LIMIT):
    root = ElementTree.fromstring(xml_bytes)
    items = []
    rss_entries = root.findall("./channel/item")
    atom_entries = root.findall("{http://www.w3.org/2005/Atom}entry")
    for entry in rss_entries:
        link = clean_html_text(child_text(entry, ("link", "guid")))
        item = RSSItem(
            source_id=source.pk,
            source_name=source.name,
            title=clean_html_text(child_text(entry, ("title",))) or "Без заголовка",
            description=clean_html_text(child_text(entry, ("description", "{http://purl.org/rss/1.0/modules/content/}encoded"))),
            link=link,
            published_at=parse_datetime(child_text(entry, ("pubDate", "published", "updated"))),
        )
        if item.link or item.title:
            items.append(item)
    for entry in atom_entries:
        item = RSSItem(
            source_id=source.pk,
            source_name=source.name,
            title=clean_html_text(child_text(entry, ("{http://www.w3.org/2005/Atom}title",))) or "Без заголовка",
            description=clean_html_text(child_text(entry, ("{http://www.w3.org/2005/Atom}summary", "{http://www.w3.org/2005/Atom}content"))),
            link=atom_link(entry),
            published_at=parse_datetime(child_text(entry, ("{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated"))),
        )
        if item.link or item.title:
            items.append(item)
    if limit and limit > 0:
        return items[:limit]
    return items


def item_uid(source, item):
    if item.link:
        raw_key = f"{source.pk}|{item.link.strip()}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    raw_key = "|".join(
        (
            str(source.pk),
            str(item.link or ""),
            str(item.published_at.isoformat() if item.published_at else ""),
            str(item.title or ""),
        )
    )
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def save_rss_items(source, items, min_published_at=None):
    from news.models import RSSNewsItem

    threshold = min_published_at or rss_fresh_threshold()
    saved = []
    for item in items:
        if not item.published_at or item.published_at < threshold:
            continue
        uid = item_uid(source, item)
        news_item, _created = RSSNewsItem.objects.get_or_create(
            item_uid=uid,
            defaults={
                "source": source,
                "title": item.title[:500],
                "description": item.description,
                "search_text": f"{item.title or ''}\n{item.description or ''}".casefold(),
                "link": item.link[:2000],
                "published_at": item.published_at,
                "image_url": getattr(item, "image_url", ""),
                "original_source_name": getattr(item, "original_source_name", ""),
            },
        )
        saved.append(news_item)
    return saved


def delete_rss_cache_for_sources(source_ids=None):
    from news.models import RSSSource

    sources = RSSSource.objects.all()
    if source_ids is not None:
        sources = sources.filter(pk__in=source_ids)
    cache.delete_many([cache_key_for_source(source) for source in sources])


def cleanup_expired_rss_items(source_ids=None):
    from news.models import RSSNewsItem

    queryset = RSSNewsItem.objects.filter(published_at__lt=rss_fresh_threshold())
    if source_ids is not None:
        queryset = queryset.filter(source_id__in=source_ids)
    expired_source_ids = list(queryset.values_list("source_id", flat=True).distinct())
    deleted_count = 0
    if expired_source_ids:
        deleted_count, _details = queryset.delete()
        delete_rss_cache_for_sources(expired_source_ids)
    return deleted_count


def feed_metadata(xml_bytes):
    root = ElementTree.fromstring(xml_bytes)
    rss_title = child_text(root.find("./channel") or root, ("title",))
    rss_site_url = child_text(root.find("./channel") or root, ("link",))
    atom_title = child_text(root, ("{http://www.w3.org/2005/Atom}title",))
    site_url = rss_site_url or atom_link(root)
    return clean_html_text(rss_title or atom_title), clean_html_text(site_url)


def fetch_feed_bytes(feed_url):
    validated_url = validate_public_feed_url(feed_url)
    request = urllib.request.Request(
        validated_url,
        headers={
            "User-Agent": "Mozilla/5.0 Django RSS reader",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(request, timeout=RSS_HTTP_TIMEOUT) as response:
        return response.read(RSS_MAX_BYTES)


def validate_feed_source(feed_url):
    from news.pizzint import PIZZINT_OSINT_FEED_URL, fetch_pizzint_osint_items
    if feed_url == PIZZINT_OSINT_FEED_URL:
        source = type("TempSource", (), {"pk": 0, "name": "PizzINT OSINT Feed"})()
        fetch_pizzint_osint_items(source)
        return "PizzINT OSINT Feed", "https://www.pizzint.watch/"
    from news.pizzint import PIZZINT_FEED_URL, fetch_pizzint_items
    if feed_url.rstrip("/") == PIZZINT_FEED_URL:
        source = type("TempSource", (), {"pk": 0, "name": "PizzINT Intel"})()
        fetch_pizzint_items(source)
        return "PizzINT Intel", PIZZINT_FEED_URL
    xml_bytes = fetch_feed_bytes(feed_url)
    title, site_url = feed_metadata(xml_bytes)
    temp_source = type("TempRSSSource", (), {"pk": 0, "name": title or "RSS", "feed_url": feed_url})()
    items = parse_rss_items(xml_bytes, temp_source)
    if not title and not items:
        raise ValueError("URL не містить RSS/Atom стрічку.")
    return title, site_url


def fetch_source_items(source, force_refresh=False, min_published_at=None):
    key = cache_key_for_source(source)
    if not force_refresh:
        cached = cache.get(key)
        if cached is not None:
            save_rss_items(source, cached, min_published_at=min_published_at)
            return cached
    try:
        from news.pizzint import PIZZINT_FEED_URL, fetch_pizzint_items, PIZZINT_OSINT_FEED_URL, fetch_pizzint_osint_items
        if source.feed_url.rstrip("/") == PIZZINT_FEED_URL:
            items = fetch_pizzint_items(source)
        elif source.feed_url == PIZZINT_OSINT_FEED_URL:
            items = fetch_pizzint_osint_items(source)
        else:
            xml_bytes = fetch_feed_bytes(source.feed_url)
            item_limit = 0 if min_published_at else RSS_ITEM_LIMIT
            items = parse_rss_items(xml_bytes, source, limit=item_limit)
        save_rss_items(source, items, min_published_at=min_published_at)
        source.last_fetch_at = timezone.now()
        source.last_fetch_status = "ok"
        source.last_fetch_error = ""
        source.save(update_fields=("last_fetch_at", "last_fetch_status", "last_fetch_error", "updated_at"))
    except Exception as exc:
        logger.exception("Failed to fetch RSS source", extra={"source_id": source.pk, "feed_url": source.feed_url})
        items = []
        source.last_fetch_at = timezone.now()
        source.last_fetch_status = "error"
        source.last_fetch_error = str(exc)[:1000]
        source.save(update_fields=("last_fetch_at", "last_fetch_status", "last_fetch_error", "updated_at"))
    cache.set(key, items, RSS_CACHE_TTL)
    return items


def collect_rss_items(
    sources,
    force_refresh=False,
    min_published_at=None,
    progress_callback=None,
):
    sources = list(sources)
    total_sources = len(sources)
    seen = set()
    items = []
    for source_index, source in enumerate(sources, start=1):
        if progress_callback:
            progress_callback(source, source_index, total_sources)
        for item in fetch_source_items(source, force_refresh=force_refresh, min_published_at=min_published_at):
            dedupe_key = (item.link or f"{item.source_id}:{item.title}").strip()
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            items.append(item)
    return sorted(items, key=lambda item: item.published_at or timezone.datetime.min.replace(tzinfo=datetime_timezone.utc), reverse=True)


def filter_items_by_period(items, period):
    if period == "all":
        return items
    delta = PERIOD_DELTAS.get(period)
    if not delta:
        return items
    threshold = timezone.now() - delta
    return [item for item in items if item.published_at and item.published_at >= threshold]
