import ipaddress
import json
import logging
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests


logger = logging.getLogger(__name__)


class SourceFetchError(Exception):
    pass


DIRECT_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
CONTENT_CONTAINER_HINTS = ("article", "content", "post", "entry", "news", "story")


class ArticleTextExtractor(HTMLParser):
    ignored_tags = {"script", "style", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored_depth = 0
        self.parts = []
        self.metadata = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.ignored_tags:
            self.ignored_depth += 1
            return
        if tag == "meta":
            attributes = dict(attrs)
            meta_name = (
                attributes.get("property") or attributes.get("name") or ""
            ).lower()
            if meta_name in {"description", "og:title", "og:description"}:
                content = attributes.get("content", "").strip()
                if content:
                    self.metadata.append(content)

    def handle_endtag(self, tag):
        if tag.lower() in self.ignored_tags and self.ignored_depth:
            self.ignored_depth -= 1

    def handle_data(self, data):
        if not self.ignored_depth:
            cleaned = " ".join(data.split())
            if cleaned:
                self.parts.append(cleaned)

    def text(self):
        combined = "\n".join(self.metadata + self.parts)
        return combined[:50000]


class ArticleImageExtractor(HTMLParser):
    image_meta_names = {
        "og:image",
        "og:image:url",
        "twitter:image",
        "twitter:image:src",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.image_url = ""

    def handle_starttag(self, tag, attrs):
        if self.image_url:
            return
        attributes = dict(attrs)
        if tag.lower() == "meta":
            meta_name = (
                attributes.get("property") or attributes.get("name") or ""
            ).lower()
            if meta_name in self.image_meta_names:
                self.image_url = attributes.get("content", "").strip()


def normalize_article_text(value):
    text = str(value or "").replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def iter_jsonld_objects(value):
    try:
        payload = json.loads(str(value or "").strip())
    except (TypeError, ValueError):
        return
    stack = [payload]
    while stack:
        item = stack.pop(0)
        if isinstance(item, dict):
            yield item
            graph = item.get("@graph")
            if isinstance(graph, list):
                stack.extend(graph)
        elif isinstance(item, list):
            stack.extend(item)


def jsonld_type_matches(item):
    item_type = item.get("@type")
    if isinstance(item_type, list):
        values = item_type
    else:
        values = [item_type]
    return any(str(value or "").lower() in {"article", "newsarticle", "reportage", "blogposting"} for value in values)


def jsonld_image_value(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("url") or value.get("contentUrl") or ""
    if isinstance(value, list):
        for item in value:
            image_url = jsonld_image_value(item)
            if image_url:
                return image_url
    return ""


def parse_jsonld_articles(scripts):
    articles = []
    for script in scripts:
        for item in iter_jsonld_objects(script) or []:
            if jsonld_type_matches(item):
                articles.append(item)
    return articles


def content_container_score(tag, attrs):
    if tag in {"article", "main"}:
        return 2
    attributes = dict(attrs)
    marker = f"{attributes.get('id', '')} {attributes.get('class', '')}".lower()
    return 1 if any(hint in marker for hint in CONTENT_CONTAINER_HINTS) else 0


class ArticleDetailsExtractor(HTMLParser):
    ignored_tags = {"script", "style", "noscript", "svg", "template", "nav", "footer", "header", "form", "aside", "button"}
    boundary_tags = {"p", "br", "div", "section", "article", "main", "li", "h1", "h2", "h3"}
    image_meta_names = {
        "og:image",
        "og:image:url",
        "twitter:image",
        "twitter:image:src",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored_depth = 0
        self.jsonld_depth = 0
        self.jsonld_parts = []
        self.jsonld_scripts = []
        self.metadata = {}
        self.body_parts = []
        self.article_parts = []
        self.main_parts = []
        self.content_parts = []
        self.container_stack = []
        self.article_depth = 0
        self.main_depth = 0
        self.content_depth = 0
        self.article_image_url = ""

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attributes = dict(attrs)
        if tag == "script" and "application/ld+json" in attributes.get("type", "").lower():
            self.jsonld_depth += 1
            self.jsonld_parts = []
            return
        if tag in self.ignored_tags:
            self.ignored_depth += 1
            return
        if tag == "meta":
            meta_name = (attributes.get("property") or attributes.get("name") or "").lower()
            content = attributes.get("content", "").strip()
            if content and meta_name in {
                "description",
                "og:title",
                "og:description",
                "article:published_time",
                *self.image_meta_names,
            }:
                self.metadata.setdefault(meta_name, content)
            return

        score = content_container_score(tag, attrs)
        if score:
            self.container_stack.append((tag, score))
            if tag == "article" or score == 2:
                self.article_depth += 1
            if tag == "main":
                self.main_depth += 1
            self.content_depth += 1

        if tag == "img" and not self.article_image_url and (self.article_depth or self.main_depth):
            self.article_image_url = attributes.get("src") or attributes.get("data-src") or attributes.get("data-original") or ""

        if tag in self.boundary_tags:
            self._append_text("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script" and self.jsonld_depth:
            self.jsonld_depth -= 1
            script_text = "".join(self.jsonld_parts).strip()
            if script_text:
                self.jsonld_scripts.append(script_text)
            self.jsonld_parts = []
            return
        if tag in self.ignored_tags and self.ignored_depth:
            self.ignored_depth -= 1
            return
        if tag in self.boundary_tags:
            self._append_text("\n")
        if self.container_stack and self.container_stack[-1][0] == tag:
            popped_tag, score = self.container_stack.pop()
            if popped_tag == "article" or score == 2:
                self.article_depth = max(0, self.article_depth - 1)
            if popped_tag == "main":
                self.main_depth = max(0, self.main_depth - 1)
            self.content_depth = max(0, self.content_depth - 1)

    def handle_data(self, data):
        if self.jsonld_depth:
            self.jsonld_parts.append(data)
            return
        if self.ignored_depth:
            return
        cleaned = " ".join(str(data or "").split())
        if cleaned:
            self._append_text(cleaned)

    def _append_text(self, text):
        self.body_parts.append(text)
        if self.article_depth:
            self.article_parts.append(text)
        if self.main_depth:
            self.main_parts.append(text)
        if self.content_depth:
            self.content_parts.append(text)

    def _text(self, parts):
        return normalize_article_text(" ".join(parts).replace(" \n ", "\n").replace("\n ", "\n"))

    def details(self, page_url):
        jsonld_articles = parse_jsonld_articles(self.jsonld_scripts)
        jsonld_article = jsonld_articles[0] if jsonld_articles else {}
        jsonld_text = normalize_article_text(jsonld_article.get("articleBody", ""))
        article_text = self._text(self.article_parts)
        main_text = self._text(self.main_parts)
        content_text = self._text(self.content_parts)
        body_text = self._text(self.body_parts)
        meta_text = "\n".join(
            text for text in (self.metadata.get("description", ""), self.metadata.get("og:description", "")) if text
        )
        text = jsonld_text or article_text or main_text or content_text or normalize_article_text(f"{meta_text}\n{body_text}")
        image_url = (
            self.metadata.get("og:image")
            or self.metadata.get("og:image:url")
            or jsonld_image_value(jsonld_article.get("image"))
            or self.article_image_url
            or self.metadata.get("twitter:image")
            or self.metadata.get("twitter:image:src")
        )
        if image_url:
            image_url = urljoin(page_url, image_url)
        title = (
            jsonld_article.get("headline")
            or jsonld_article.get("name")
            or self.metadata.get("og:title")
            or ""
        )
        published_at = jsonld_article.get("datePublished") or jsonld_article.get("dateModified") or self.metadata.get("article:published_time") or ""
        return {
            "title": normalize_article_text(title),
            "text": text[:50000],
            "image_url": image_url,
            "published_at": published_at,
        }


def validate_public_url(url):
    parsed_url = urlsplit(str(url or "").strip())
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
        raise SourceFetchError("Введіть коректне http- або https-посилання.")

    try:
        addresses = socket.getaddrinfo(parsed_url.hostname, parsed_url.port)
    except socket.gaierror as error:
        raise SourceFetchError("Не вдалося знайти сайт за цим посиланням.") from error

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise SourceFetchError("Внутрішні та локальні адреси заборонені.")
    return parsed_url.geturl()


def fetch_article_page(url, *, max_size=2_000_000):
    initial_url = str(url or "").strip()
    current_url = initial_url
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }
    fallback_headers = {
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
    }
    fallback_used = False
    session = requests.Session()

    try:
        for _ in range(4):
            current_url = validate_public_url(current_url)
            parsed_current_url = urlsplit(current_url)
            request_headers = {
                **headers,
                "Referer": f"{parsed_current_url.scheme}://{parsed_current_url.netloc}/",
            }
            if fallback_used:
                request_headers.update(fallback_headers)

            try:
                response = session.get(
                    current_url,
                    headers=request_headers,
                    timeout=(5, 20),
                    # Redirects are followed below so every destination first
                    # passes validate_public_url (SSRF protection).
                    allow_redirects=False,
                    stream=True,
                )
            except requests.exceptions.Timeout as error:
                logger.warning("News source timeout: initial_url=%s url=%s", initial_url, current_url)
                raise SourceFetchError("Сайт не відповів вчасно. Спробуйте ще раз пізніше.") from error
            except requests.exceptions.SSLError as error:
                logger.warning("News source SSL error: initial_url=%s url=%s error=%s", initial_url, current_url, error)
                raise SourceFetchError("Не вдалося встановити безпечне SSL-з'єднання із сайтом.") from error
            except requests.exceptions.ConnectionError as error:
                logger.warning("News source connection error: initial_url=%s url=%s error=%s", initial_url, current_url, error)
                raise SourceFetchError("Не вдалося з'єднатися із сайтом новини.") from error
            except requests.RequestException as error:
                logger.warning("News source request error: initial_url=%s url=%s error=%s", initial_url, current_url, error)
                raise SourceFetchError("Не вдалося завантажити сторінку новини.") from error

            response_url = str(response.url or current_url)
            logger.info(
                "News source response: initial_url=%s status=%s final_url=%s fallback=%s",
                initial_url,
                response.status_code,
                response_url,
                fallback_used,
            )

            if response.status_code == 403 and not fallback_used:
                response.close()
                fallback_used = True
                logger.info(
                    "News source retry after 403: initial_url=%s url=%s fallback=true",
                    initial_url,
                    current_url,
                )
                continue

            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise SourceFetchError("Сайт повернув порожнє перенаправлення.")
                current_url = urljoin(response_url, location)
                continue

            if response.status_code == 403:
                response.close()
                logger.warning(
                    "News source forbidden after fallback: initial_url=%s final_url=%s",
                    initial_url,
                    response_url,
                )
                raise SourceFetchError(
                    "Сайт заборонив автоматичне завантаження (HTTP 403). "
                    "Імпортуйте текст статті з браузера."
                )

            if response.status_code == 404:
                response.close()
                logger.info("News source not found: initial_url=%s final_url=%s", initial_url, response_url)
                raise SourceFetchError("Сторінку новини не знайдено (HTTP 404).")

            try:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").lower()
                if "text/html" not in content_type and "text/plain" not in content_type:
                    raise SourceFetchError("Посилання не веде на текстову сторінку.")

                chunks = []
                total_size = 0
                for chunk in response.iter_content(chunk_size=16384):
                    total_size += len(chunk)
                    if total_size > max_size:
                        raise SourceFetchError("Сторінка завелика для автоматичної обробки.")
                    chunks.append(chunk)
                encoding = response.encoding or "utf-8"
            except requests.RequestException as error:
                logger.warning(
                    "News source HTTP error: initial_url=%s status=%s final_url=%s error=%s",
                    initial_url,
                    response.status_code,
                    response_url,
                    error,
                )
                raise SourceFetchError(f"Сайт повернув помилку HTTP {response.status_code}.") from error
            finally:
                response.close()

            page_text = b"".join(chunks).decode(encoding, errors="replace")
            return response_url, content_type, page_text

        raise SourceFetchError("Сайт виконав занадто багато перенаправлень.")
    finally:
        session.close()


def fetch_article_text(url):
    _, content_type, page_text = fetch_article_page(url)
    if "text/plain" in content_type:
        extracted_text = normalize_article_text(page_text[:50000])
    else:
        parser = ArticleDetailsExtractor()
        parser.feed(page_text)
        extracted_text = parser.details(url)["text"]

    if len(extracted_text.split()) < 20:
        raise SourceFetchError("На сторінці не знайдено достатньо тексту новини.")
    return extracted_text


def fetch_article_details(url):
    page_url, content_type, page_text = fetch_article_page(url)
    if "text/plain" in content_type:
        text = normalize_article_text(page_text[:50000])
        if len(text.split()) < 20:
            raise SourceFetchError("На сторінці не знайдено достатньо тексту новини.")
        return {"title": "", "text": text, "image_url": "", "published_at": ""}
    parser = ArticleDetailsExtractor()
    parser.feed(page_text)
    details = parser.details(page_url)
    if len(str(details.get("text") or "").split()) < 20:
        raise SourceFetchError("На сторінці не знайдено достатньо тексту новини.")
    return details


def fetch_article_image_url(url):
    public_url = validate_public_url(url)
    if is_direct_image_url(public_url):
        return public_url
    page_url, content_type, page_text = fetch_article_page(url, max_size=1_000_000)
    if "text/html" not in content_type:
        return ""

    parser = ArticleDetailsExtractor()
    parser.feed(page_text)
    image_url = parser.details(page_url)["image_url"]
    if not image_url:
        return ""
    return image_url


def is_direct_image_url(url):
    path = urlsplit(str(url or "")).path.lower()
    return any(path.endswith(extension) for extension in DIRECT_IMAGE_EXTENSIONS)
