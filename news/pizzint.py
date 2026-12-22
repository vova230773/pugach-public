"""Read the public structured briefs embedded in PizzINT's Intel page."""
from html.parser import HTMLParser
import json
import re
from urllib.parse import quote, urlsplit

PIZZINT_FEED_URL = "https://www.pizzint.watch/intel"
PIZZINT_OSINT_FEED_URL = "https://www.pizzint.watch/api/osint-feed?includeMedia=1&limit=100"


def parse_pizzint_osint_items(payload, source):
    from news.rss import RSSItem, parse_datetime
    if not isinstance(payload, dict) or payload.get("success") is not True or not isinstance(payload.get("tweets"), list):
        raise ValueError("PizzINT OSINT: некоректна відповідь стрічки.")
    seen = set()
    items = []
    for row in payload["tweets"]:
        if not isinstance(row, dict):
            continue
        identity = str(row.get("id") or "")
        text = row.get("text")
        date = parse_datetime(row.get("timestamp"))
        link = row.get("url")
        if not identity.isdecimal() or not isinstance(text, str) or not text.strip() or not date or not isinstance(link, str):
            continue
        parsed = urlsplit(link)
        if parsed.scheme != "https" or parsed.hostname not in {"x.com", "twitter.com", "www.x.com", "www.twitter.com"}:
            continue
        if identity in seen:
            continue
        seen.add(identity)
        images = []
        for key in ("media_full", "media"):
            media = row.get(key)
            if isinstance(media, list):
                images.extend(media)
        image = next((url for url in images if isinstance(url, str) and url.startswith("https://")
                      and not re.search(r'\.(mp4|webm|m3u8)(?:$|[?])',urlsplit(url).path,re.I)), "")
        handle = row.get("handle")
        author = "PizzINT OSINT" + (" · @" + handle.lstrip("@") if isinstance(handle, str) and handle else "")
        items.append(RSSItem(source_id=source.pk,source_name=source.name,title=text.strip().splitlines()[0][:500],
            description=text.strip(),link=link,published_at=date,image_url=image,original_source_name=author))
    return items


def fetch_pizzint_osint_items(source):
    from news.rss import fetch_feed_bytes
    return parse_pizzint_osint_items(json.loads(fetch_feed_bytes(PIZZINT_OSINT_FEED_URL)),source)


class IntelPageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_script = False
        self.current = []
        self.payloads = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True
            self.current = []

    def handle_data(self, data):
        if self.in_script:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.in_script:
            self.in_script = False
            script = "".join(self.current).strip()
            prefix = "self.__next_f.push("
            if script.startswith(prefix):
                try:
                    args = json.JSONDecoder().raw_decode(script[len(prefix):])[0]
                except (ValueError, TypeError):
                    return
                if isinstance(args, list) and len(args) > 1 and isinstance(args[1], str):
                    self.payloads.append(args[1])


def parse_pizzint_items(page, source):
    from news.rss import RSSItem, parse_datetime
    parser = IntelPageParser()
    parser.feed(page)
    payload = "".join(parser.payloads)
    matched = False
    seen = set()
    items = []
    for match in re.finditer(r'"briefs"\s*:\s*', payload):
        try:
            rows, _ = json.JSONDecoder().raw_decode(payload[match.end():])
        except ValueError:
            continue
        if not isinstance(rows, list):
            continue
        matched = True
        for row in rows:
            if not isinstance(row, dict):
                continue
            slug, title = row.get("slug"), row.get("title")
            date = parse_datetime(row.get("published_at"))
            if not isinstance(slug, str) or not isinstance(title, str) or not slug or not title or not date:
                continue
            if slug in seen:
                continue
            seen.add(slug)
            image_url = row.get("cover_image") or ""
            if not isinstance(image_url, str) or not image_url.startswith("https://"):
                image_url = ""
            summary = row.get("summary") or ""
            items.append(RSSItem(source_id=source.pk, source_name=source.name, title=title,
                description=summary if isinstance(summary, str) else "", link=PIZZINT_FEED_URL+"/"+quote(slug,safe=""),
                published_at=date, image_url=image_url))
    if not matched:
        raise ValueError("PizzINT: структуровану стрічку не знайдено. Можливо, формат сторінки змінився.")
    return items


def fetch_pizzint_items(source):
    from news.source import fetch_article_page
    _, content_type, page = fetch_article_page(PIZZINT_FEED_URL)
    if "html" not in content_type:
        raise ValueError("PizzINT повернув відповідь у неочікуваному форматі.")
    return parse_pizzint_items(page, source)
