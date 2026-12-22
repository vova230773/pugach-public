from io import BytesIO
import logging

from django.utils import timezone
from PIL import Image, UnidentifiedImageError
import requests

from news.source import SourceFetchError, fetch_article_image_url, validate_public_url
from news.word_export import format_short_news_text


logger = logging.getLogger(__name__)
IMAGE_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
}
IMAGE_DOWNLOAD_TIMEOUT = (5, 15)
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def add_textbox(slide, left, top, width, height, text, font_size, *, bold=False, color=None):
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN, MSO_AUTO_SIZE
    from pptx.util import Pt

    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    paragraph = frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.LEFT
    run = paragraph.add_run()
    run.text = text
    run.font.name = "Arial"
    run.font.size = Pt(font_size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)
    return box


def image_bytes_to_png_stream(content):
    if not content:
        raise ValueError("empty image content")
    with Image.open(BytesIO(content)) as image:
        image.load()
        image = image.convert("RGBA" if image.mode in {"RGBA", "LA", "P"} else "RGB")
        output = BytesIO()
        image.save(output, format="PNG")
        output.seek(0)
        return output


def image_stream_for_article(article):
    attachment = getattr(article, "attachment", None)
    if attachment:
        try:
            attachment.open("rb")
            return image_bytes_to_png_stream(attachment.read())
        except (FileNotFoundError, OSError, UnidentifiedImageError, ValueError) as error:
            logger.warning("Не вдалося додати локальне фото новини %s у презентацію: %s", getattr(article, "pk", ""), error)
        finally:
            try:
                attachment.close()
            except Exception:
                pass
    return key_photo_stream_for_article(article)


def key_photo_stream_for_article(article):
    source_url = str(getattr(article, "original_url", "") or "").strip()
    if not source_url:
        return None
    try:
        image_url = fetch_article_image_url(source_url)
        if not image_url:
            return None
        return download_image_stream(image_url)
    except (SourceFetchError, requests.RequestException, UnidentifiedImageError, OSError, ValueError) as error:
        logger.warning("Не вдалося завантажити ключове фото новини %s у презентацію: %s", getattr(article, "pk", ""), error)
        return None


def download_image_stream(image_url):
    image_url = validate_public_url(image_url)
    response = requests.get(
        image_url,
        headers=IMAGE_DOWNLOAD_HEADERS,
        timeout=IMAGE_DOWNLOAD_TIMEOUT,
        allow_redirects=True,
    )
    try:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if not content_type.startswith("image/"):
            raise ValueError(f"Content-Type {content_type or '-'}")
        content = response.content or b""
        if not content:
            raise ValueError("empty response")
        if len(content) > MAX_IMAGE_BYTES:
            raise ValueError("image is too large")
        return image_bytes_to_png_stream(content)
    finally:
        response.close()


def add_article_image(slide, article, left, top, max_width, max_height):
    image_stream = image_stream_for_article(article)
    if not image_stream:
        return
    with Image.open(image_stream) as image:
        width_px, height_px = image.size
    image_stream.seek(0)
    if not width_px or not height_px:
        return
    scale = min(max_width / width_px, max_height / height_px)
    width = int(width_px * scale)
    height = int(height_px * scale)
    slide.shapes.add_picture(
        image_stream,
        int(left + (max_width - width) / 2),
        int(top + (max_height - height) / 2),
        width=width,
        height=height,
    )


def build_selected_short_descriptions_presentation(articles, current_date=None, presentation_journal=False):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    blank_layout = presentation.slide_layouts[6]

    current_date = current_date or timezone.localdate()
    slide = presentation.slides.add_slide(blank_layout)
    background = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, presentation.slide_width, presentation.slide_height)
    background.fill.solid()
    background.fill.fore_color.rgb = RGBColor(20, 37, 63)
    background.line.fill.background()
    add_textbox(
        slide,
        Inches(1.05),
        Inches(2.35),
        Inches(11.2),
        Inches(1.0),
        "Головні події в Україні та світі",
        36,
        bold=True,
        color=(255, 255, 255),
    )
    add_textbox(
        slide,
        Inches(1.08),
        Inches(3.55),
        Inches(5.0),
        Inches(0.45),
        current_date.strftime("%d.%m.%Y"),
        22,
        color=(219, 234, 254),
    )

    # Long presentation descriptions continue on additional slides, never clipped.
    if presentation_journal:
        from types import SimpleNamespace
        paginated = []
        for article in articles:
            text = str(article.paragraph_summary or "").strip()
            chunks = []
            while len(text) > 650:
                cut = text.rfind(" ", 0, 651)
                cut = cut if cut > 300 else 650
                chunks.append(text[:cut])
                text = text[cut:].lstrip()
            chunks.append(text)
            for index, chunk in enumerate(chunks):
                paginated.append(SimpleNamespace(title=article.title + (" (продовження)" if index else ""),
                    paragraph_summary=chunk, attachment=article.attachment,
                    source_photo=article.source_photo, original_url=article.original_url))
        articles = paginated
    for article in articles:
        slide = presentation.slides.add_slide(blank_layout)
        slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, presentation.slide_width, presentation.slide_height).fill.solid()
        slide.shapes[0].fill.fore_color.rgb = RGBColor(247, 249, 252)
        country_text = article.title if presentation_journal else f"{getattr(article, 'country', '') or ''}".strip()
        country_box = add_textbox(
            slide,
            Inches(0.55),
            Inches(0.35),
            Inches(12.2),
            Inches(1.05),
            country_text,
            (18 if presentation_journal and len(country_text) > 100 else 26),
            bold=True,
            color=(17, 24, 39),
        )
        country_box.text_frame.margin_left = Pt(2)
        country_box.text_frame.margin_right = Pt(2)
        add_textbox(
            slide,
            Inches(0.65),
            Inches(1.6),
            Inches(6.25),
            Inches(4.95),
            article.paragraph_summary if presentation_journal else format_short_news_text(article.sentence_summary),
            20,
            color=(31, 41, 55),
        )
        add_article_image(
            slide,
            article,
            Inches(7.15),
            Inches(1.6),
            Inches(5.55),
            Inches(4.95),
        )

    output = BytesIO()
    presentation.save(output)
    output.seek(0)
    return output
