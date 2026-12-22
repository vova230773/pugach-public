import re
from copy import deepcopy
from datetime import date
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Inches, Pt, RGBColor
from docx.table import _Row
from PIL import Image, ImageDraw, ImageFont

from news.warship_api import fetch_losses_for_date


BLUE = RGBColor(46, 116, 181)
MUTED = RGBColor(100, 108, 117)
LIGHT_BLUE = RGBColor(221, 235, 247)
LIGHT_RED = RGBColor(252, 228, 214)
WHITE = RGBColor(255, 255, 255)
JOURNAL_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "news" / "uploaded_template.docx"

WARSHIP_CHART_EQUIPMENT = (
    ("submarines", "підводних човнів"),
    ("warships_cutters", "кораблів/катерів"),
    ("helicopters", "гелікоптерів"),
    ("planes", "літаків"),
    ("aa_warfare_systems", "засоби протиповітряної оборони"),
    ("mlrs", "реактивних систем залпового вогню"),
    ("atgm_srbm_systems", "НРК"),
    ("special_military_equip", "спеціальної техніки"),
    ("cruise_missiles", "крилатих ракет"),
    ("tanks", "танків"),
    ("armoured_fighting_vehicles", "бойових броньованих машин"),
    ("artillery_systems", "артилерійських систем"),
    ("vehicles_fuel_tanks", "автомобільної техніки та цистерн з паливом"),
    ("uav_systems", "безпілотників оперативно-тактичного рівня"),
)


COUNTRY_PATTERNS = (
    ("\u0423\u043a\u0440\u0430\u0457\u043d\u0430", ("\u0443\u043a\u0440\u0430\u0457\u043d\u0430", "\u0443\u043a\u0440\u0430\u0457\u043d\u0438", "\u0443\u043a\u0440\u0430\u0457\u043d\u0456", "\u0443\u043a\u0440\u0430\u0457\u043d\u0443", "\u0443\u043a\u0440\u0430\u0457\u043d\u043e\u044e")),
    ("\u0440\u043e\u0441\u0456\u044f", ("\u0440\u043e\u0441\u0456\u044f", "\u0440\u043e\u0441\u0456\u0457", "\u0440\u043e\u0441\u0456\u044e", "\u0440\u043e\u0441\u0456\u0454\u044e", "\u0440\u0444")),
    ("\u0421\u0428\u0410", ("\u0441\u0448\u0430", "\u0441\u043f\u043e\u043b\u0443\u0447\u0435\u043d\u0456 \u0448\u0442\u0430\u0442\u0438", "\u0441\u043f\u043e\u043b\u0443\u0447\u0435\u043d\u0438\u0445 \u0448\u0442\u0430\u0442\u0456\u0432", "\u0430\u043c\u0435\u0440\u0438\u043a\u0430", "\u0430\u043c\u0435\u0440\u0438\u043a\u0438")),
    ("\u0404\u0421", ("\u0454\u0441", "\u0454\u0432\u0440\u043e\u0441\u043e\u044e\u0437", "\u0454\u0432\u0440\u043e\u0441\u043e\u044e\u0437\u0443", "\u0454\u0432\u0440\u043e\u0441\u043e\u044e\u0437\u0456", "\u0454\u0432\u0440\u043e\u043f\u0435\u0439\u0441\u044c\u043a\u0438\u0439 \u0441\u043e\u044e\u0437", "\u0454\u0432\u0440\u043e\u043f\u0435\u0439\u0441\u044c\u043a\u043e\u0433\u043e \u0441\u043e\u044e\u0437\u0443", "\u0454\u0432\u0440\u043e\u043f\u0435\u0439\u0441\u044c\u043a\u043e\u043c\u0443 \u0441\u043e\u044e\u0437\u0456")),
    ("\u041a\u0438\u0442\u0430\u0439", ("\u043a\u0438\u0442\u0430\u0439", "\u043a\u0438\u0442\u0430\u044e", "\u043a\u0438\u0442\u0430\u0457", "\u043a\u0438\u0442\u0430\u0454\u043c", "\u043a\u043d\u0440")),
    ("\u0411\u0456\u043b\u043e\u0440\u0443\u0441\u044c", ("\u0431\u0456\u043b\u043e\u0440\u0443\u0441\u044c", "\u0431\u0456\u043b\u043e\u0440\u0443\u0441\u0456", "\u0431\u0456\u043b\u043e\u0440\u0443\u0441\u0441\u044e")),
    ("\u041f\u043e\u043b\u044c\u0449\u0430", ("\u043f\u043e\u043b\u044c\u0449\u0430", "\u043f\u043e\u043b\u044c\u0449\u0456", "\u043f\u043e\u043b\u044c\u0449\u0443", "\u043f\u043e\u043b\u044c\u0449\u0435\u044e")),
    ("\u041d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0430", ("\u043d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0430", "\u043d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0438", "\u043d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0456", "\u043d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0443", "\u043d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u043e\u044e")),
    ("\u0424\u0440\u0430\u043d\u0446\u0456\u044f", ("\u0444\u0440\u0430\u043d\u0446\u0456\u044f", "\u0444\u0440\u0430\u043d\u0446\u0456\u0457", "\u0444\u0440\u0430\u043d\u0446\u0456\u044e", "\u0444\u0440\u0430\u043d\u0446\u0456\u0454\u044e")),
    ("\u0412\u0435\u043b\u0438\u043a\u0430 \u0411\u0440\u0438\u0442\u0430\u043d\u0456\u044f", ("\u0432\u0435\u043b\u0438\u043a\u0430 \u0431\u0440\u0438\u0442\u0430\u043d\u0456\u044f", "\u0432\u0435\u043b\u0438\u043a\u043e\u0457 \u0431\u0440\u0438\u0442\u0430\u043d\u0456\u0457", "\u0432\u0435\u043b\u0438\u043a\u0443 \u0431\u0440\u0438\u0442\u0430\u043d\u0456\u044e", "\u0431\u0440\u0438\u0442\u0430\u043d\u0456\u044f", "\u0431\u0440\u0438\u0442\u0430\u043d\u0456\u0457")),
    ("\u0406\u0442\u0430\u043b\u0456\u044f", ("\u0456\u0442\u0430\u043b\u0456\u044f", "\u0456\u0442\u0430\u043b\u0456\u0457", "\u0456\u0442\u0430\u043b\u0456\u044e", "\u0456\u0442\u0430\u043b\u0456\u0454\u044e")),
    ("\u0406\u0441\u043f\u0430\u043d\u0456\u044f", ("\u0456\u0441\u043f\u0430\u043d\u0456\u044f", "\u0456\u0441\u043f\u0430\u043d\u0456\u0457", "\u0456\u0441\u043f\u0430\u043d\u0456\u044e", "\u0456\u0441\u043f\u0430\u043d\u0456\u0454\u044e")),
    ("\u0422\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0430", ("\u0442\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0430", "\u0442\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0438", "\u0442\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0456", "\u0442\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0443")),
    ("\u0406\u0440\u0430\u043d", ("\u0456\u0440\u0430\u043d", "\u0456\u0440\u0430\u043d\u0443", "\u0456\u0440\u0430\u043d\u0456", "\u0456\u0440\u0430\u043d\u043e\u043c")),
    ("\u0406\u0437\u0440\u0430\u0457\u043b\u044c", ("\u0456\u0437\u0440\u0430\u0457\u043b\u044c", "\u0456\u0437\u0440\u0430\u0457\u043b\u044e", "\u0456\u0437\u0440\u0430\u0457\u043b\u0456", "\u0456\u0437\u0440\u0430\u0457\u043b\u0435\u043c")),
    ("\u041a\u0430\u043d\u0430\u0434\u0430", ("\u043a\u0430\u043d\u0430\u0434\u0430", "\u043a\u0430\u043d\u0430\u0434\u0438", "\u043a\u0430\u043d\u0430\u0434\u0456", "\u043a\u0430\u043d\u0430\u0434\u0443", "\u043a\u0430\u043d\u0430\u0434\u043e\u044e")),
    ("\u042f\u043f\u043e\u043d\u0456\u044f", ("\u044f\u043f\u043e\u043d\u0456\u044f", "\u044f\u043f\u043e\u043d\u0456\u0457", "\u044f\u043f\u043e\u043d\u0456\u044e", "\u044f\u043f\u043e\u043d\u0456\u0454\u044e")),
    ("\u0406\u043d\u0434\u0456\u044f", ("\u0456\u043d\u0434\u0456\u044f", "\u0456\u043d\u0434\u0456\u0457", "\u0456\u043d\u0434\u0456\u044e", "\u0456\u043d\u0434\u0456\u0454\u044e")),
    ("\u0410\u0432\u0441\u0442\u0440\u0430\u043b\u0456\u044f", ("\u0430\u0432\u0441\u0442\u0440\u0430\u043b\u0456\u044f", "\u0430\u0432\u0441\u0442\u0440\u0430\u043b\u0456\u0457", "\u0430\u0432\u0441\u0442\u0440\u0430\u043b\u0456\u044e")),
    ("\u0423\u0433\u043e\u0440\u0449\u0438\u043d\u0430", ("\u0443\u0433\u043e\u0440\u0449\u0438\u043d\u0430", "\u0443\u0433\u043e\u0440\u0449\u0438\u043d\u0438", "\u0443\u0433\u043e\u0440\u0449\u0438\u043d\u0456", "\u0443\u0433\u043e\u0440\u0449\u0438\u043d\u0443")),
    ("\u0420\u0443\u043c\u0443\u043d\u0456\u044f", ("\u0440\u0443\u043c\u0443\u043d\u0456\u044f", "\u0440\u0443\u043c\u0443\u043d\u0456\u0457", "\u0440\u0443\u043c\u0443\u043d\u0456\u044e")),
    ("\u041c\u043e\u043b\u0434\u043e\u0432\u0430", ("\u043c\u043e\u043b\u0434\u043e\u0432\u0430", "\u043c\u043e\u043b\u0434\u043e\u0432\u0438", "\u043c\u043e\u043b\u0434\u043e\u0432\u0456", "\u043c\u043e\u043b\u0434\u043e\u0432\u0443")),
    ("\u041b\u0438\u0442\u0432\u0430", ("\u043b\u0438\u0442\u0432\u0430", "\u043b\u0438\u0442\u0432\u0438", "\u043b\u0438\u0442\u0432\u0456", "\u043b\u0438\u0442\u0432\u0443")),
    ("\u041b\u0430\u0442\u0432\u0456\u044f", ("\u043b\u0430\u0442\u0432\u0456\u044f", "\u043b\u0430\u0442\u0432\u0456\u0457", "\u043b\u0430\u0442\u0432\u0456\u044e")),
    ("\u0415\u0441\u0442\u043e\u043d\u0456\u044f", ("\u0435\u0441\u0442\u043e\u043d\u0456\u044f", "\u0435\u0441\u0442\u043e\u043d\u0456\u0457", "\u0435\u0441\u0442\u043e\u043d\u0456\u044e")),
    ("\u0413\u0440\u0443\u0437\u0456\u044f", ("\u0433\u0440\u0443\u0437\u0456\u044f", "\u0433\u0440\u0443\u0437\u0456\u0457", "\u0433\u0440\u0443\u0437\u0456\u044e")),
    ("\u0406\u0440\u0430\u043a", ("\u0456\u0440\u0430\u043a", "\u0456\u0440\u0430\u043a\u0443", "\u0456\u0440\u0430\u043a\u043e\u043c")),
    ("\u0404\u0433\u0438\u043f\u0435\u0442", ("\u0454\u0433\u0438\u043f\u0435\u0442", "\u0454\u0433\u0438\u043f\u0442\u0443", "\u0454\u0433\u0438\u043f\u0442\u0456")),
)

CITY_COUNTRY_PATTERNS = (
    ("\u0423\u043a\u0440\u0430\u0457\u043d\u0430", ("\u043a\u0438\u0457\u0432", "\u043a\u0438\u0454\u0432\u0456", "\u043a\u0438\u0454\u0432\u0430", "\u0445\u0430\u0440\u043a\u0456\u0432", "\u0445\u0430\u0440\u043a\u043e\u0432\u0456", "\u043e\u0434\u0435\u0441\u0430", "\u043e\u0434\u0435\u0441\u0456", "\u043b\u044c\u0432\u0456\u0432", "\u043b\u044c\u0432\u043e\u0432\u0456", "\u0434\u043d\u0456\u043f\u0440\u043e", "\u0437\u0430\u043f\u043e\u0440\u0456\u0436\u0436\u044f", "\u0445\u0435\u0440\u0441\u043e\u043d", "\u043c\u0438\u043a\u043e\u043b\u0430\u0457\u0432")),
    ("\u0440\u043e\u0441\u0456\u044f", ("\u043c\u043e\u0441\u043a\u0432\u0430", "\u043c\u043e\u0441\u043a\u0432\u0456", "\u043c\u043e\u0441\u043a\u0432\u0438", "\u0441\u0430\u043d\u043a\u0442-\u043f\u0435\u0442\u0435\u0440\u0431\u0443\u0440\u0433", "\u043f\u0435\u0442\u0435\u0440\u0431\u0443\u0440\u0433", "\u0431\u0454\u043b\u0433\u043e\u0440\u043e\u0434", "\u043a\u0443\u0440\u0441\u043a", "\u0431\u0440\u044f\u043d\u0441\u044c\u043a", "\u0432\u043e\u0440\u043e\u043d\u0435\u0436", "\u043a\u0430\u0437\u0430\u043d\u044c", "\u0441\u043e\u0447\u0456")),
    ("\u0421\u0428\u0410", ("\u0432\u0430\u0448\u0438\u043d\u0433\u0442\u043e\u043d", "\u0432\u0430\u0448\u0438\u043d\u0433\u0442\u043e\u043d\u0456", "\u043d\u044c\u044e-\u0439\u043e\u0440\u043a", "\u043d\u044c\u044e-\u0439\u043e\u0440\u043a\u0443", "\u043b\u043e\u0441-\u0430\u043d\u0434\u0436\u0435\u043b\u0435\u0441", "\u0447\u0438\u043a\u0430\u0433\u043e")),
    ("\u041a\u0438\u0442\u0430\u0439", ("\u043f\u0435\u043a\u0456\u043d", "\u043f\u0435\u043a\u0456\u043d\u0456", "\u0448\u0430\u043d\u0445\u0430\u0439", "\u0433\u043e\u043d\u043a\u043e\u043d\u0433")),
    ("\u0411\u0456\u043b\u043e\u0440\u0443\u0441\u044c", ("\u043c\u0456\u043d\u0441\u044c\u043a", "\u043c\u0456\u043d\u0441\u044c\u043a\u0443", "\u0433\u043e\u043c\u0435\u043b\u044c")),
    ("\u041f\u043e\u043b\u044c\u0449\u0430", ("\u0432\u0430\u0440\u0448\u0430\u0432\u0430", "\u0432\u0430\u0440\u0448\u0430\u0432\u0456", "\u043a\u0440\u0430\u043a\u0456\u0432", "\u043b\u044e\u0431\u043b\u0456\u043d")),
    ("\u041d\u0456\u043c\u0435\u0447\u0447\u0438\u043d\u0430", ("\u0431\u0435\u0440\u043b\u0456\u043d", "\u0431\u0435\u0440\u043b\u0456\u043d\u0456", "\u043c\u044e\u043d\u0445\u0435\u043d", "\u0433\u0430\u043c\u0431\u0443\u0440\u0433")),
    ("\u0424\u0440\u0430\u043d\u0446\u0456\u044f", ("\u043f\u0430\u0440\u0438\u0436", "\u043f\u0430\u0440\u0438\u0436\u0456", "\u043c\u0430\u0440\u0441\u0435\u043b\u044c")),
    ("\u0412\u0435\u043b\u0438\u043a\u0430 \u0411\u0440\u0438\u0442\u0430\u043d\u0456\u044f", ("\u043b\u043e\u043d\u0434\u043e\u043d", "\u043b\u043e\u043d\u0434\u043e\u043d\u0456", "\u043c\u0430\u043d\u0447\u0435\u0441\u0442\u0435\u0440")),
    ("\u0406\u0442\u0430\u043b\u0456\u044f", ("\u0440\u0438\u043c", "\u0440\u0438\u043c\u0456", "\u043c\u0456\u043b\u0430\u043d")),
    ("\u0422\u0443\u0440\u0435\u0447\u0447\u0438\u043d\u0430", ("\u0430\u043d\u043a\u0430\u0440\u0430", "\u0430\u043d\u043a\u0430\u0440\u0456", "\u0441\u0442\u0430\u043c\u0431\u0443\u043b", "\u0441\u0442\u0430\u043c\u0431\u0443\u043b\u0456")),
    ("\u0406\u0440\u0430\u043d", ("\u0442\u0435\u0433\u0435\u0440\u0430\u043d", "\u0442\u0435\u0433\u0435\u0440\u0430\u043d\u0456")),
    ("\u0406\u0437\u0440\u0430\u0457\u043b\u044c", ("\u0442\u0435\u043b\u044c-\u0430\u0432\u0456\u0432", "\u0454\u0440\u0443\u0441\u0430\u043b\u0438\u043c")),
)


def extract_countries(text):
    found = []
    lowered = str(text or "").casefold()
    for patterns in (COUNTRY_PATTERNS, CITY_COUNTRY_PATTERNS):
        for country, forms in patterns:
            if country in found:
                continue
            for form in forms:
                pattern = rf"(?<![\w-]){re.escape(form.casefold())}(?![\w-])"
                if re.search(pattern, lowered):
                    found.append(country)
                    break
    return found


def primary_country_for_text(text):
    lowered = str(text or "").casefold()
    matches = []
    for priority, patterns in enumerate((COUNTRY_PATTERNS, CITY_COUNTRY_PATTERNS)):
        for country, forms in patterns:
            for form in forms:
                pattern = rf"(?<![\w-]){re.escape(form.casefold())}(?![\w-])"
                match = re.search(pattern, lowered)
                if match:
                    matches.append((match.start(), priority, country))
                    break
    if not matches:
        return "Інше"
    matches.sort(key=lambda item: (item[0], item[1]))
    return display_country_name(matches[0][2])


def set_run_font(run, size=11, bold=False, color=None, name="Calibri"):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), name)
    run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = color


def shade_cell(cell, color):
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), f"{color[0]:02X}{color[1]:02X}{color[2]:02X}")
    cell._tc.get_or_add_tcPr().append(shading)


def add_hyperlink(paragraph, url, text):
    relationship_id = paragraph.part.relate_to(
        url,
        RELATIONSHIP_TYPE.HYPERLINK,
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.extend((color, underline))
    text_element = OxmlElement("w:t")
    text_element.text = text
    run.extend((properties, text_element))
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def add_section_heading(document, text):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(12)
    paragraph.paragraph_format.space_after = Pt(6)
    run = paragraph.add_run(text)
    set_run_font(run, size=13, bold=True, color=BLUE)
    return paragraph


def add_text_lines(document, text, list_kind=None):
    lines = str(text or "").splitlines()
    if not lines:
        lines = ["Не заповнено"]

    for line in lines:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.paragraph_format.line_spacing = 1.1
        run = paragraph.add_run(line)
        set_run_font(run)

def create_document(document_title, header_label):
    document = Document()
    section = document.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1)
    section.right_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.1

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    header_run = header.add_run(header_label)
    set_run_font(header_run, size=9, color=MUTED)

    title = document.add_paragraph()
    title.paragraph_format.space_after = Pt(16)
    title_run = title.add_run(document_title)
    set_run_font(title_run, size=23, bold=True)
    return document


def add_news_fields(document, fields):

    add_section_heading(document, "Посилання на оригінал новини")
    source_url = str(fields.get("original_url", "")).strip()
    source_paragraph = document.add_paragraph()
    source_paragraph.paragraph_format.space_after = Pt(6)
    parsed_url = urlsplit(source_url)
    if source_url and parsed_url.scheme in {"http", "https"} and parsed_url.netloc:
        add_hyperlink(source_paragraph, source_url, source_url)
    else:
        run = source_paragraph.add_run(source_url or "Не заповнено")
        set_run_font(run)

    add_section_heading(document, "Країна")
    add_text_lines(document, fields.get("country"))

    add_section_heading(document, "Короткий опис в одному реченні")
    add_text_lines(document, fields.get("sentence_summary"))

    add_section_heading(document, "Заголовок")
    add_text_lines(document, fields.get("title"), list_kind="number")

    add_section_heading(document, "Короткий опис в абзаці")
    add_text_lines(document, fields.get("paragraph_summary"), list_kind="bullet")


def build_news_document(fields):
    document = create_document("Матеріали новини", "Новина")
    add_news_fields(document, fields)

    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output




def preserve_substituted_text(text):
    value = str(text or "")
    if not value:
        return "Не заповнено. "
    end_index = len(value.rstrip())
    if end_index == 0:
        return value
    last_char = value[end_index - 1]
    if last_char == ".":
        return value
    separator = "" if end_index < len(value) else " "
    return f"{value[:end_index]}.{separator}{value[end_index:]}"


def template_text_lines(text):
    return preserve_substituted_text(text).splitlines() or [""]


def normalize_substituted_text(text):
    return preserve_substituted_text(text)


def ensure_period_space(line):
    return preserve_substituted_text(line)

def copy_paragraph_properties(source_paragraph, target_paragraph):
    source_properties = source_paragraph._p.pPr
    if source_properties is None:
        return
    target_properties = target_paragraph._p.get_or_add_pPr()
    target_paragraph._p.remove(target_properties)
    target_paragraph._p.insert(0, deepcopy(source_properties))

def clear_template_cell(cell):
    first_paragraph = cell.paragraphs[0]
    for extra_paragraph in list(cell.paragraphs[1:]):
        extra_paragraph._element.getparent().remove(extra_paragraph._element)
    for run in first_paragraph.runs:
        run.text = ""


def keep_row_on_one_page(row):
    tr_pr = row._tr.trPr
    if tr_pr is None:
        tr_pr = OxmlElement("w:trPr")
        row._tr.insert(0, tr_pr)
    if not any(child.tag == qn("w:cantSplit") for child in tr_pr):
        tr_pr.append(OxmlElement("w:cantSplit"))
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_together = True


def keep_heading_row_with_next(row):
    keep_row_on_one_page(row)
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = True


def set_template_cell(cell, text, *, bold=False):
    lines = template_text_lines(text)
    first_paragraph = cell.paragraphs[0]
    for extra_paragraph in list(cell.paragraphs[1:]):
        extra_paragraph._element.getparent().remove(extra_paragraph._element)

    if first_paragraph.runs:
        first_run = first_paragraph.runs[0]
        for run in first_paragraph.runs[1:]:
            run.text = ""
    else:
        first_run = first_paragraph.add_run()
    first_run.text = lines[0]
    set_run_font(first_run, size=14, bold=bold, name="Calibri")

    for line in lines[1:]:
        paragraph = cell.add_paragraph()
        copy_paragraph_properties(first_paragraph, paragraph)
        run = paragraph.add_run(line)
        set_run_font(run, size=14, bold=bold, name="Calibri")

def table_row_text(row):
    return "\n".join(cell.text for cell in row.cells).casefold()

def find_table_row_index(table, needle, default=None):
    needle = str(needle or "").casefold()
    for index, row in enumerate(table.rows):
        if needle in table_row_text(row):
            return index
    return default

def remove_table_row(row):
    row._tr.getparent().remove(row._tr)


def table_row_is_blank(row):
    return all(not cell.text.strip() for cell in row.cells)


def remove_blank_table_rows_after(table, anchor_row):
    while True:
        rows = list(table.rows)
        anchor_index = next(
            index for index, row in enumerate(rows) if row._tr is anchor_row._tr
        )
        next_index = anchor_index + 1
        if next_index >= len(rows) or not table_row_is_blank(rows[next_index]):
            break
        remove_table_row(rows[next_index])


def remove_empty_body_paragraphs(document):
    for paragraph in list(document.paragraphs):
        if paragraph.text.strip():
            continue
        paragraph._element.getparent().remove(paragraph._element)


def grouped_journal_articles(articles):
    groups = {
        "wide_1": [],
        "wide_2": [],
        "conclusion": [],
    }
    for article in articles:
        if getattr(article, "wide_output", "") in groups:
            groups[article.wide_output].append(article)
    return groups

def add_journal_article_rows_after(table, anchor_row, template_tr, articles, *, include_title=True):
    previous_tr = anchor_row._tr
    for index, article in enumerate(articles):
        new_tr = deepcopy(template_tr)
        previous_tr.addnext(new_tr)
        row = _Row(new_tr, table)
        if include_title:
            set_template_cell(row.cells[0], article.title, bold=True)
        else:
            clear_template_cell(row.cells[0])
        set_template_cell(row.cells[1], article.paragraph_summary)
        keep_row_on_one_page(row)
        previous_tr = new_tr

        if index < len(articles) - 1:
            spacer_tr = deepcopy(template_tr)
            previous_tr.addnext(spacer_tr)
            spacer_row = _Row(spacer_tr, table)
            for cell in spacer_row.cells:
                clear_template_cell(cell)
            previous_tr = spacer_tr


def split_conclusion_paragraphs(text):
    value = str(text or "")
    parts = [part for part in re.split(r"(?:\r?\n\s*){2,}", value) if part.strip()]
    if not parts:
        parts = [value]
    return [preserve_substituted_text(part) for part in parts]


def conclusion_text_rows(articles):
    rows = []
    for article in articles:
        rows.extend(split_conclusion_paragraphs(article.paragraph_summary))
    return rows


def add_journal_conclusion_rows_after(table, anchor_row, template_tr, articles):
    previous_tr = anchor_row._tr
    rows = conclusion_text_rows(articles)
    for index, text in enumerate(rows):
        new_tr = deepcopy(template_tr)
        previous_tr.addnext(new_tr)
        row = _Row(new_tr, table)
        clear_template_cell(row.cells[0])
        set_template_cell(row.cells[1], text)
        keep_row_on_one_page(row)
        previous_tr = new_tr

        if index < len(rows) - 1:
            spacer_tr = deepcopy(template_tr)
            previous_tr.addnext(spacer_tr)
            spacer_row = _Row(spacer_tr, table)
            for cell in spacer_row.cells:
                clear_template_cell(cell)
            previous_tr = spacer_tr
    return _Row(previous_tr, table)


def insert_blank_template_row_before(table, anchor_row, template_tr):
    spacer_tr = deepcopy(template_tr)
    anchor_row._tr.addprevious(spacer_tr)
    spacer_row = _Row(spacer_tr, table)
    for cell in spacer_row.cells:
        clear_template_cell(cell)
    return spacer_row


def ensure_single_blank_template_row_before(table, anchor_row, template_tr):
    while True:
        rows = list(table.rows)
        anchor_index = next(
            index for index, row in enumerate(rows) if row._tr is anchor_row._tr
        )
        if anchor_index == 0 or any(
            cell.text.strip() for cell in rows[anchor_index - 1].cells
        ):
            break
        remove_table_row(rows[anchor_index - 1])
    return insert_blank_template_row_before(table, anchor_row, template_tr)


def replace_war_day_marker(document, day):
    if not day:
        return
    day_text = str(day)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip() != "1540":
                    continue
                paragraph = cell.paragraphs[0]
                if paragraph.runs:
                    paragraph.runs[0].text = day_text
                    for run in paragraph.runs[1:]:
                        run.text = ""
                else:
                    paragraph.add_run(day_text)
                return


def safe_fetch_losses_for_date(selected_date):
    try:
        return fetch_losses_for_date(selected_date)
    except Exception:
        return None


def format_loss_number(value):
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


def load_chart_font(size, *, bold=False):
    candidates = (
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        "Arial Bold.ttf" if bold else "Arial.ttf",
        "calibrib.ttf" if bold else "calibri.ttf",
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def chart_numeric_value(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def wrap_chart_label(draw, text, font, max_width):
    words = str(text or "").split()
    if not words:
        return [""]
    lines = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def draw_multiline_label(draw, x, cy, lines, font, fill, line_height):
    top = cy - (len(lines) * line_height) / 2
    for index, line in enumerate(lines):
        draw.text((x, top + index * line_height), line, fill=fill, font=font, anchor="la")


def draw_chart_icon(draw, label, x, cy):
    label_text = str(label or "").casefold()
    size = 24
    left = x
    top = cy - size / 2
    right = left + size
    bottom = top + size
    badge = "#4D5A35"
    line = "#F4F1E4"
    accent = "#B6A15B"

    draw.rounded_rectangle([left, top, right, bottom], radius=5, fill=badge)

    if "особов" in label_text:
        draw.pieslice([left + 5, top + 5, right - 5, bottom - 5], 180, 360, fill=line)
        draw.rectangle([left + 5, top + 13, right - 5, top + 16], fill=line)
    elif "танк" in label_text or "броньован" in label_text:
        draw.rounded_rectangle([left + 4, top + 11, right - 4, bottom - 6], radius=3, fill=line)
        draw.rectangle([left + 9, top + 7, right - 8, top + 12], fill=line)
        draw.line([right - 8, top + 9, right - 3, top + 8], fill=line, width=2)
        draw.line([left + 6, bottom - 4, right - 6, bottom - 4], fill=accent, width=2)
    elif "артилер" in label_text or "залпов" in label_text:
        draw.line([left + 5, bottom - 6, right - 5, top + 7], fill=line, width=3)
        draw.ellipse([left + 5, bottom - 9, left + 11, bottom - 3], fill=accent)
        draw.line([right - 9, top + 9, right - 3, top + 5], fill=line, width=2)
    elif "протипов" in label_text:
        draw.polygon(
            [(left + 12, top + 4), (right - 5, top + 9), (right - 8, bottom - 5), (left + 12, bottom - 3), (left + 5, bottom - 5), (left + 5, top + 9)],
            fill=line,
        )
    elif "літак" in label_text:
        draw.polygon([(left + 4, top + 13), (right - 4, top + 5), (right - 9, top + 14)], fill=line)
        draw.polygon([(left + 9, top + 15), (right - 5, bottom - 5), (right - 12, top + 15)], fill=accent)
    elif "гелікоптер" in label_text:
        draw.line([left + 4, top + 7, right - 4, top + 7], fill=line, width=2)
        draw.rounded_rectangle([left + 7, top + 11, right - 6, bottom - 7], radius=4, fill=line)
        draw.line([right - 6, top + 14, right - 2, top + 11], fill=line, width=2)
    elif "безпілот" in label_text:
        draw.line([left + 5, cy, right - 5, cy], fill=line, width=2)
        draw.line([left + 12, top + 5, left + 12, bottom - 5], fill=line, width=2)
        for cx, yy in ((left + 5, cy), (right - 5, cy), (left + 12, top + 5), (left + 12, bottom - 5)):
            draw.ellipse([cx - 2, yy - 2, cx + 2, yy + 2], fill=accent)
    elif "кораб" in label_text:
        draw.polygon([(left + 4, top + 14), (right - 4, top + 14), (right - 8, bottom - 5), (left + 8, bottom - 5)], fill=line)
        draw.rectangle([left + 10, top + 8, right - 9, top + 13], fill=accent)
    elif "підвод" in label_text:
        draw.rounded_rectangle([left + 4, top + 10, right - 4, bottom - 8], radius=7, fill=line)
        draw.rectangle([left + 11, top + 6, right - 10, top + 11], fill=accent)
    elif "ракет" in label_text:
        draw.polygon([(left + 12, top + 4), (right - 6, bottom - 7), (left + 8, bottom - 4)], fill=line)
        draw.polygon([(left + 7, bottom - 5), (left + 4, bottom - 2), (left + 10, bottom - 3)], fill=accent)
    elif "автомоб" in label_text or "цистерн" in label_text:
        draw.rectangle([left + 4, top + 10, right - 7, bottom - 7], fill=line)
        draw.rectangle([right - 8, top + 13, right - 3, bottom - 7], fill=line)
        draw.ellipse([left + 6, bottom - 8, left + 11, bottom - 3], fill=accent)
        draw.ellipse([right - 10, bottom - 8, right - 5, bottom - 3], fill=accent)
    else:
        draw.ellipse([left + 6, top + 6, right - 6, bottom - 6], fill=line)
        draw.line([left + 12, top + 5, left + 12, bottom - 5], fill=badge, width=2)
        draw.line([left + 5, cy, right - 5, cy], fill=badge, width=2)


def draw_centered_chart_title(draw, box, title, font, fill):
    x, y, width, _height = box
    lines = wrap_chart_label(draw, title, font, width - 70)
    line_height = max(28, int(font.size * 1.16)) if hasattr(font, "size") else 30
    top = y + 16
    for index, line in enumerate(lines):
        draw.text((x + width / 2, top + index * line_height), line, fill=fill, font=font, anchor="ma")
    return top + len(lines) * line_height + 8


def draw_bar_panel(
    draw,
    box,
    title,
    items,
    *,
    bar_color="#5B9BD5",
    label_width=None,
    background="#FFFFFF",
    outline="#D9D9D9",
    grid_color="#D9D9D9",
    text_color="#404040",
    axis_color="#666666",
    title_size=42,
    label_size=19,
    value_size=19,
    axis_size=15,
    max_bar_height=32,
    tick_step=None,
):
    x, y, width, height = box
    title_font = load_chart_font(title_size, bold=True)
    label_font = load_chart_font(label_size)
    value_font = load_chart_font(value_size, bold=True)
    axis_font = load_chart_font(axis_size)

    draw.rectangle([x, y, x + width, y + height], fill=background, outline=outline)
    title_bottom = y + 20
    if title:
        title_bottom = draw_centered_chart_title(draw, box, title, title_font, text_color)

    items = [
        (label, chart_numeric_value(value))
        for label, value in items
        if value not in (None, "")
    ]
    if not items:
        draw.text(
            (x + width / 2, y + height / 2),
            "Немає даних",
            fill=axis_color,
            font=label_font,
            anchor="mm",
        )
        return

    plot_top = max(y + 34, title_bottom + 12)
    plot_bottom = y + height - 42
    label_width = label_width or min(430, int(width * 0.42))
    label_text_widths = [
        draw.textbbox((0, 0), str(label), font=label_font)[2]
        for label, _value in items
        if str(label or "").strip()
    ]
    if label_text_widths:
        max_label_width = max(80, width - 18 - 104 - 260)
        label_width = min(max(label_width, max(label_text_widths) + 28), max_label_width)
    plot_left = x + label_width + 18
    max_value = max(value for _, value in items) or 1
    if tick_step:
        tick_step = int(tick_step)
        scale_max = max(tick_step, ((max_value + tick_step - 1) // tick_step) * tick_step)
        ticks = list(range(0, scale_max + tick_step, tick_step))
    else:
        scale_max = max_value
        tick_count = 4
        ticks = [int(scale_max * step / tick_count) for step in range(tick_count + 1)]
    tick_label_widths = [
        draw.textbbox((0, 0), format_loss_number(tick_value), font=axis_font)[2]
        for tick_value in ticks
    ]
    right_margin = max(104, int((max(tick_label_widths) if tick_label_widths else 0) / 2) + 24)
    plot_right = x + width - right_margin

    for tick_value in ticks:
        gx = plot_left + (plot_right - plot_left) * tick_value / scale_max
        draw.line([gx, plot_top, gx, plot_bottom], fill=grid_color, width=1)
        draw.text(
            (gx, plot_bottom + 12),
            format_loss_number(tick_value),
            fill=axis_color,
            font=axis_font,
            anchor="ma",
        )

    row_gap = 7
    row_height = max(26, int((plot_bottom - plot_top - row_gap * (len(items) - 1)) / len(items)))
    bar_height = max(13, min(max_bar_height, int(row_height * 0.58)))

    for index, (label, value) in enumerate(items):
        cy = plot_top + index * (row_height + row_gap) + row_height / 2
        label_lines = wrap_chart_label(draw, label, label_font, label_width - 22)
        draw_multiline_label(
            draw,
            x + 14,
            cy,
            label_lines,
            label_font,
            text_color,
            line_height=max(20, int(label_size * 1.08)),
        )

        bar_width = max(2, (plot_right - plot_left) * value / scale_max)
        bar_y1 = cy - bar_height / 2
        draw.rectangle(
            [plot_left, bar_y1, plot_left + bar_width, bar_y1 + bar_height],
            fill=bar_color,
        )
        value_text = format_loss_number(value)
        value_bbox = draw.textbbox((0, 0), value_text, font=value_font)
        value_width = value_bbox[2] - value_bbox[0]
        outside_x = plot_left + bar_width + 8
        panel_right = x + width - 18
        if outside_x + value_width <= panel_right:
            draw.text(
                (outside_x, cy),
                value_text,
                fill=text_color,
                font=value_font,
                anchor="lm",
            )
        elif bar_width > value_width + 26:
            draw.text(
                (plot_left + bar_width - 10, cy),
                value_text,
                fill="#FFFFFF",
                font=value_font,
                anchor="rm",
            )
        else:
            draw.text(
                (panel_right, cy),
                value_text,
                fill=text_color,
                font=value_font,
                anchor="rm",
            )

def build_warship_chart_image(payload):
    if not payload:
        return None

    stats = payload.get("stats") or {}
    increase = payload.get("increase") or {}
    equipment_total = [(label, stats.get(key)) for key, label in WARSHIP_CHART_EQUIPMENT]
    equipment_daily = [(label, increase.get(key, 0)) for key, label in WARSHIP_CHART_EQUIPMENT]
    equipment_total.sort(key=lambda item: chart_numeric_value(item[1]), reverse=True)
    equipment_daily.sort(key=lambda item: chart_numeric_value(item[1]), reverse=True)

    personnel_total = stats.get("personnel_units")
    personnel_daily = increase.get("personnel_units")
    if not any((equipment_total, equipment_daily, personnel_total, personnel_daily)):
        return None

    image = Image.new("RGB", (1800, 1650), "#FFFFFF")
    draw = ImageDraw.Draw(image)

    dark_panel = {
        "background": "#3B3B3B",
        "outline": "#4A4A4A",
        "grid_color": "#525252",
        "text_color": "#F2F2F2",
        "axis_color": "#E6E6E6",
    }
    light_panel = {
        "background": "#F2F2F2",
        "outline": "#D0D0D0",
        "grid_color": "#D4D4D4",
        "text_color": "#3D3D3D",
        "axis_color": "#555555",
    }

    draw_bar_panel(
        draw,
        (20, 20, 1760, 390),
        "Втрати особового складу противника за добу",
        [("", personnel_daily)],
        label_width=40,
        title_size=42,
        label_size=24,
        value_size=24,
        max_bar_height=96,
        tick_step=200,
        **dark_panel,
    )
    draw_bar_panel(
        draw,
        (20, 410, 880, 820),
        "Втрати техніки противника за добу",
        equipment_daily,
        label_width=385,
        title_size=36,
        label_size=24,
        value_size=24,
        **dark_panel,
    )
    draw_bar_panel(
        draw,
        (900, 410, 880, 820),
        "Втрати техніки та озброєння противника",
        equipment_total,
        label_width=395,
        title_size=47,
        label_size=24,
        value_size=24,
        **light_panel,
    )
    draw_bar_panel(
        draw,
        (20, 1230, 1760, 400),
        "Втрати особового складу противника з початку повномасштабного вторгнення рф",
        [("", personnel_total)],
        label_width=40,
        title_size=44,
        label_size=24,
        value_size=24,
        max_bar_height=96,
        tick_step=200000,
        **light_panel,
    )
    output = BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    return output


def add_warship_infographic(document, selected_date, payload=None):
    if payload is None:
        payload = safe_fetch_losses_for_date(selected_date)
    document.add_paragraph()

    chart_image = build_warship_chart_image(payload)
    if not chart_image:
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run("Дані для інфографіки не отримано.")
        set_run_font(run, size=11, color=MUTED, name="Calibri")
        return

    chart_paragraph = document.add_paragraph()
    chart_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    chart_run = chart_paragraph.add_run()
    chart_run.add_picture(chart_image, width=Cm(18.5))


def pdf_wrap_text(draw, text, font, max_width):
    lines = []
    for source_line in str(text or "").splitlines() or [""]:
        words = source_line.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


def pdf_text_height(draw, text, font, max_width, line_height):
    return len(pdf_wrap_text(draw, text, font, max_width)) * line_height


def pdf_draw_wrapped_text(draw, x, y, text, font, fill, max_width, line_height):
    for line in pdf_wrap_text(draw, text, font, max_width):
        draw.text((x, y), line, fill=fill, font=font)
        y += line_height
    return y


def build_news_journal_pdf(articles, selected_date):
    warship_payload = safe_fetch_losses_for_date(selected_date)
    page_width, page_height = 1240, 1754
    margin_x, margin_top, margin_bottom = 80, 70, 70
    content_width = page_width - margin_x * 2
    title_width = 330
    text_x = margin_x + title_width + 30
    text_width = page_width - text_x - margin_x
    title_font = load_chart_font(32, bold=True)
    section_font = load_chart_font(33, bold=True)
    news_title_font = load_chart_font(25, bold=True)
    news_text_font = load_chart_font(25)
    small_font = load_chart_font(22)
    line_height = 34
    section_line_height = 42
    pages = []

    def new_page():
        page = Image.new("RGB", (page_width, page_height), "#FFFFFF")
        draw = ImageDraw.Draw(page)
        pages.append(page)
        return page, draw, margin_top

    _, draw, y = new_page()
    header = f"Інформаційне зведення станом на {selected_date.strftime('%d.%m.%Y')} р."
    draw.text((margin_x, y), header, fill="#222222", font=title_font)
    y += 56
    if (warship_payload or {}).get("day"):
        draw.text((margin_x, y), f"{warship_payload.get('day')}-й день війни", fill="#555555", font=small_font)
        y += 42

    def ensure_space(height):
        nonlocal draw, y
        if y + height <= page_height - margin_bottom:
            return
        _, draw, y = new_page()

    def add_section(text, *, before_gap=False):
        nonlocal y
        if before_gap:
            y += line_height
        height = pdf_text_height(draw, text, section_font, content_width, section_line_height) + 30
        ensure_space(height)
        y = pdf_draw_wrapped_text(draw, margin_x, y, text, section_font, "#111111", content_width, section_line_height)
        y += 22

    def add_article(article, *, include_title=True):
        nonlocal y
        article_title = preserve_substituted_text(article.title) if include_title else ""
        article_text = preserve_substituted_text(article.paragraph_summary)
        title_height = pdf_text_height(draw, article_title, news_title_font, title_width, line_height) if include_title else 0
        text_height = pdf_text_height(draw, article_text, news_text_font, text_width, line_height)
        block_height = max(title_height, text_height) + 34
        ensure_space(block_height)
        start_y = y
        if include_title:
            pdf_draw_wrapped_text(draw, margin_x, start_y, article_title, news_title_font, "#111111", title_width, line_height)
        pdf_draw_wrapped_text(draw, text_x, start_y, article_text, news_text_font, "#111111", text_width, line_height)
        y += block_height

    groups = grouped_journal_articles(articles)
    add_section("ЩОДО ЗБРОЙНОЇ АГРЕСІЇ РФ")
    for article in groups["wide_1"]:
        add_article(article)
    add_section("ПОДІЇ СУСПІЛЬНО-ПОЛІТИЧНОЇ ОБСТАНОВКИ В УКРАЇНІ", before_gap=True)
    for article in groups["wide_2"]:
        add_article(article)
    add_section("ВИСНОВКИ", before_gap=True)
    for article in groups["conclusion"]:
        add_article(article, include_title=False)

    chart_image = build_warship_chart_image(warship_payload)
    if chart_image:
        chart = Image.open(chart_image).convert("RGB")
        scale = min(content_width / chart.width, (page_height - margin_top - margin_bottom) / chart.height)
        chart_size = (int(chart.width * scale), int(chart.height * scale))
        chart = chart.resize(chart_size, Image.Resampling.LANCZOS)
        ensure_space(chart.height + 24)
        pages[-1].paste(chart, (margin_x, y))

    output = BytesIO()
    pages[0].save(output, format="PDF", save_all=True, append_images=pages[1:])
    output.seek(0)
    return output


def build_news_journal_document(articles, selected_date):
    warship_payload = safe_fetch_losses_for_date(selected_date)
    if JOURNAL_TEMPLATE_PATH.exists():
        document = Document(JOURNAL_TEMPLATE_PATH)
        normal = document.styles["Normal"]
        normal.font.name = "Times New Roman"
        normal._element.rPr.rFonts.set(qn("w:ascii"), "Times New Roman")
        normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Times New Roman")
        normal.font.size = Pt(14)
        section = document.sections[0]
        section.right_margin = Cm(0.5)
        replace_war_day_marker(document, (warship_payload or {}).get("day"))
        table = document.tables[0]
        placeholder_row_index = next(
            (
                index
                for index, row in enumerate(table.rows)
                if "*\u0417\u0410\u0413\u041e\u041b\u041e\u0412\u041e\u041a*" in row.cells[0].text
                or "&\u0437\u0430\u0433\u043e\u043b\u043e\u0432\u043e\u043a" in row.cells[0].text.casefold()
            ),
            4,
        )
        placeholder_tr = table.rows[placeholder_row_index]._tr

        groups = grouped_journal_articles(articles)
        block_anchor_indexes = (
            ("wide_1", find_table_row_index(table, "\u0429\u041e\u0414\u041e \u0417\u0411\u0420\u041e\u0419\u041d\u041e\u0407 \u0410\u0413\u0420\u0415\u0421\u0406\u0407 \u0420\u0424", 3)),
            ("wide_2", find_table_row_index(table, "\u041f\u041e\u0414\u0406\u0407 \u0421\u0423\u0421\u041f\u0406\u041b\u042c\u041d\u041e-\u041f\u041e\u041b\u0406\u0422\u0418\u0427\u041d\u041e\u0407 \u041e\u0411\u0421\u0422\u0410\u041d\u041e\u0412\u041a\u0418", 5)),
            ("conclusion", find_table_row_index(table, "\u0412\u0418\u0421\u041d\u041e\u0412\u041a\u0418", 8)),
        )
        block_anchors = tuple(
            (group_key, table.rows[anchor_index])
            for group_key, anchor_index in block_anchor_indexes
            if anchor_index is not None
        )
        conclusion_tail_row = None
        for group_key, anchor_row in block_anchors:
            if anchor_row is None:
                continue
            if group_key == "wide_2":
                insert_blank_template_row_before(table, anchor_row, placeholder_tr)
            elif group_key == "conclusion":
                ensure_single_blank_template_row_before(table, anchor_row, placeholder_tr)
            if group_key in {"wide_2", "conclusion"} and groups[group_key]:
                keep_heading_row_with_next(anchor_row)
            if group_key == "conclusion":
                conclusion_tail_row = add_journal_conclusion_rows_after(
                    table,
                    anchor_row,
                    placeholder_tr,
                    groups[group_key],
                )
            else:
                add_journal_article_rows_after(
                    table,
                    anchor_row,
                    placeholder_tr,
                    groups[group_key],
                )

        remove_table_row(_Row(placeholder_tr, table))
        if conclusion_tail_row is not None:
            remove_blank_table_rows_after(table, conclusion_tail_row)
        remove_empty_body_paragraphs(document)
        add_warship_infographic(document, selected_date, warship_payload)

        output = BytesIO()
        document.save(output)
        output.seek(0)
        return output

    document = Document()
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(3)
    section.right_margin = Cm(0.5)
    section.bottom_margin = Cm(2)
    section.left_margin = Cm(0)

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal._element.rPr.rFonts.set(qn("w:ascii"), "Times New Roman")
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Times New Roman")
    normal.font.size = Pt(14)
    normal.paragraph_format.space_after = Pt(0)

    table = document.add_table(rows=4, cols=2)
    table.style = "Table Grid"
    table.allow_autofit = False
    column_widths = (Cm(6), Cm(13.7))
    for column, width in zip(table.columns, column_widths):
        for cell in column.cells:
            cell.width = width

    def set_cell(cell, text, *, size=14, bold=False, italic=False, align=None, name="Times New Roman"):
        cell.text = ""
        lines = str(text or "").splitlines() or [""]
        for index, line in enumerate(lines):
            paragraph = cell.paragraphs[0] if index == 0 else cell.add_paragraph()
            paragraph.alignment = align
            paragraph.paragraph_format.space_after = Pt(0)
            run = paragraph.add_run(line)
            set_run_font(run, size=size, bold=bold, name=name)
            run.italic = italic

    set_cell(
        table.cell(0, 0),
        (warship_payload or {}).get("day") or "1540",
        size=20,
        bold=True,
        italic=True,
        align=WD_ALIGN_PARAGRAPH.RIGHT,
    )
    set_cell(
        table.cell(0, 1),
        "\u0406\u043d\u0444\u043e\u0440\u043c\u0430\u0446\u0456\u044f \u043e\u0442\u0440\u0438\u043c\u0430\u043d\u0430 \u0437\u0430 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u0430\u043c\u0438 \u043c\u043e\u043d\u0456\u0442\u043e\u0440\u0438\u043d\u0433\u0443 \u0456\u043d\u0442\u0435\u0440\u043d\u0435\u0442-\u0417\u041c\u0406\n\u0442\u0430 \u0441\u043e\u0446\u0456\u0430\u043b\u044c\u043d\u0438\u0445 \u043c\u0435\u0440\u0435\u0436.",
        size=12,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )
    set_cell(
        table.cell(1, 0),
        "\u0429\u043e\u0434\u043e \u0437\u043c\u0456\u043d \u0432 \u043e\u043f\u0435\u0440\u0430\u0442\u0438\u0432\u043d\u0456\u0439 \u043e\u0431\u0441\u0442\u0430\u043d\u043e\u0432\u0446\u0456 \u0442\u0430 \u0432\u0438\u0441\u0432\u0456\u0442\u043b\u0435\u043d\u043d\u044f \u0441\u043e\u0446\u0456\u0430\u043b\u044c\u043d\u043e-\u043f\u043e\u043b\u0456\u0442\u0438\u0447\u043d\u0438\u0445 \u043f\u043e\u0434\u0456\u0439 \u0432 \u0423\u043a\u0440\u0430\u0457\u043d\u0456 \u0442\u0430 \u0441\u0432\u0456\u0442\u0456, \u044f\u043a\u0456 \u0432\u0456\u0434\u0431\u0443\u043b\u0438\u0441\u044f \u043f\u0440\u043e\u0442\u044f\u0433\u043e\u043c \u0434\u043e\u0431\u0438",
    )
    set_cell(table.cell(1, 1), "OSINT", size=72, align=WD_ALIGN_PARAGRAPH.CENTER)
    set_cell(table.cell(2, 0), "")
    set_cell(table.cell(2, 1), "")
    set_cell(table.cell(3, 0), "")
    set_cell(
        table.cell(3, 1),
        "\u0429\u041e\u0414\u041e \u0417\u0411\u0420\u041e\u0419\u041d\u041e\u0407 \u0410\u0413\u0420\u0415\u0421\u0406\u0407 \u0420\u0424",
        size=16,
        bold=True,
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )

    def add_fallback_articles(group_articles, *, include_title=True):
        for index, article in enumerate(group_articles):
            row = table.add_row()
            for cell, width in zip(row.cells, column_widths):
                cell.width = width
            set_cell(row.cells[0], preserve_substituted_text(article.title) if include_title else "", bold=True, name="Calibri")
            set_cell(row.cells[1], preserve_substituted_text(article.paragraph_summary), name="Calibri")
            keep_row_on_one_page(row)
            if index < len(group_articles) - 1:
                spacer_row = table.add_row()
                for cell, width in zip(spacer_row.cells, column_widths):
                    cell.width = width
                    set_cell(cell, "")

    def add_fallback_conclusions(group_articles):
        rows = conclusion_text_rows(group_articles)
        for index, text in enumerate(rows):
            row = table.add_row()
            for cell, width in zip(row.cells, column_widths):
                cell.width = width
            set_cell(row.cells[0], "")
            set_cell(row.cells[1], text, name="Calibri")
            keep_row_on_one_page(row)
            if index < len(rows) - 1:
                spacer_row = table.add_row()
                for cell, width in zip(spacer_row.cells, column_widths):
                    cell.width = width
                    set_cell(cell, "")

    groups = grouped_journal_articles(articles)
    add_fallback_articles(groups["wide_1"])
    blank_before_heading_row = table.add_row()
    for cell, width in zip(blank_before_heading_row.cells, column_widths):
        cell.width = width
        set_cell(cell, "")
    heading_row = table.add_row()
    for cell, width in zip(heading_row.cells, column_widths):
        cell.width = width
    set_cell(heading_row.cells[0], "")
    set_cell(heading_row.cells[1], "\u041f\u041e\u0414\u0406\u0407 \u0421\u0423\u0421\u041f\u0406\u041b\u042c\u041d\u041e-\u041f\u041e\u041b\u0406\u0422\u0418\u0427\u041d\u041e\u0407 \u041e\u0411\u0421\u0422\u0410\u041d\u041e\u0412\u041a\u0418 \u0412 \u0423\u041a\u0420\u0410\u0407\u041d\u0406", size=16, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    if groups["wide_2"]:
        keep_heading_row_with_next(heading_row)
    add_fallback_articles(groups["wide_2"])
    blank_before_conclusion_row = table.add_row()
    for cell, width in zip(blank_before_conclusion_row.cells, column_widths):
        cell.width = width
        set_cell(cell, "")
    conclusion_row = table.add_row()
    for cell, width in zip(conclusion_row.cells, column_widths):
        cell.width = width
    set_cell(conclusion_row.cells[0], "")
    set_cell(conclusion_row.cells[1], "\u0412\u0418\u0421\u041d\u041e\u0412\u041a\u0418", size=16, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    if groups["conclusion"]:
        keep_heading_row_with_next(conclusion_row)
    add_fallback_conclusions(groups["conclusion"])
    add_warship_infographic(document, selected_date, warship_payload)

    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output


def format_short_news_text(text):
    value = str(text or "")
    if not value:
        return "Не заповнено."
    end_index = len(value.rstrip())
    if end_index == 0:
        return value
    if value[end_index - 1] == ".":
        return value
    return f"{value[:end_index]}.{value[end_index:]}"

def display_country_name(country):
    if str(country or "").casefold() == "\u0440\u043e\u0441\u0456\u044f":
        return "\u0440\u0444"
    return country


SELECTED_SHORT_COUNTRY_ORDER = {
    "\u0423\u043a\u0440\u0430\u0457\u043d\u0430": 0,
    "\u0440\u0444": 1,
    "\u0421\u0428\u0410": 2,
    "\u0404\u0421": 3,
}


def selected_short_country_sort_key(indexed_group):
    index, (country, _) = indexed_group
    return (SELECTED_SHORT_COUNTRY_ORDER.get(country, 4), index)


def build_selected_short_descriptions_document(articles, current_date=None):
    document = Document()
    section = document.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1)
    section.right_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)

    for style_name in ("Normal",):
        style = document.styles[style_name]
        style.font.name = "Times New Roman"
        style._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), "Times New Roman")
        style._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), "Times New Roman")
        style.font.size = Pt(14)
        style.paragraph_format.space_after = Pt(8)
        style.paragraph_format.line_spacing = 1.15

    current_date = current_date or date.today()
    title = document.add_paragraph()
    title_run = title.add_run("*\u0413\u043e\u043b\u043e\u0432\u043d\u0456 \u043f\u043e\u0434\u0456\u0457 \u0432 \u0423\u043a\u0440\u0430\u0457\u043d\u0456 \u0442\u0430 \u0441\u0432\u0456\u0442\u0456*")
    set_run_font(title_run, size=14, bold=True, name="Times New Roman")

    date_paragraph = document.add_paragraph()
    date_run = date_paragraph.add_run(
        f"станом на {current_date.strftime('%d.%m.%Y')}"
    )
    set_run_font(date_run, size=14, bold=True, name="Times New Roman")

    document.add_paragraph()

    grouped_articles = []
    group_index_by_country = {}
    for article in articles:
        short_description = format_short_news_text(article.sentence_summary)
        country_name = display_country_name(
            str(getattr(article, "country", "")).strip()
        ) or primary_country_for_text(short_description)
        if country_name not in group_index_by_country:
            group_index_by_country[country_name] = len(grouped_articles)
            grouped_articles.append((country_name, []))
        grouped_articles[group_index_by_country[country_name]][1].append(short_description)

    ordered_grouped_articles = [
        group for _, group in sorted(enumerate(grouped_articles), key=selected_short_country_sort_key)
    ]

    for country_index, (country, descriptions) in enumerate(ordered_grouped_articles):
        if country_index > 0:
            document.add_paragraph()
        country_paragraph = document.add_paragraph()
        country_run = country_paragraph.add_run(f"*{country}*")
        set_run_font(country_run, size=14, bold=True, name="Times New Roman")

        for description_index, short_description in enumerate(descriptions):
            paragraph = document.add_paragraph()
            run = paragraph.add_run(short_description)
            set_run_font(run, size=14, name="Times New Roman")
            if description_index < len(descriptions) - 1:
                document.add_paragraph()

    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output

























