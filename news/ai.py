import json
import re

import requests
from django.conf import settings
from django.utils.html import strip_tags
from django.utils import timezone
from news.services.ai_prompts import apply_prompt
from news.ai_prompt_catalog import DEFAULTS

# Compatibility exports; runtime requests resolve their editable prompts through the service.
SYSTEM_INSTRUCTIONS = DEFAULTS["syntax"]["system_prompt"]
GENERATE_NEWS_INSTRUCTIONS = DEFAULTS["generate"]["system_prompt"]


class SyntaxControlError(Exception):
    pass


RSS_AI_SELECTION_LIMIT = 50


def rss_priority_headline(title):
    """Keep explicit requested people/officeholders even if the small model omits them."""
    text = strip_tags(str(title or "")).casefold()
    people = (
        r"\b(?:зеленськ\w*|зеленск\w*|zelensk\w*|трамп(?:а|у|ом|ові|е|ів)?|trump|"
        r"руб[іи]о|rubio|мерц(?:а|у|ом|і)?|merz|ле[\s-]+пен\w*|le[\s-]+pen)\b"
    )
    if re.search(people, text):
        return True
    offices = (
        r"\b(?:міністр\w*|министр\w*|minister\w*|ministres?|ministros?|ministras?|"
        r"прем[’'ʼ]?єр|премьер|канцлер\w*|chancellor|kanzler(?:in)?)\b"
    )
    if re.search(offices, text):
        # A sports league or a film premiere is not a head of government.
        if not re.search(r"\b(?:прем[’'ʼ]?єр|премьер)[\s-]*(?:ліг|лиг|фільм|фильм|серіал)", text):
            return True
    return bool(
        re.search(r"\b(?:президент\w*|president\w*|président\w*)\b", text)
        and not re.search(r"\b(?:фіфа|фифа|fifa|уефа|uefa|клуб\w*|компан\w*|корпорац\w*)\b", text)
    )


def select_relevant_rss_news(items):
    """Classify one bounded batch; return only validated IDs from that batch."""
    if not items or len(items) > RSS_AI_SELECTION_LIMIT:
        raise SyntaxControlError("Для відбору потрібно від 1 до 50 новин.")
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано доступ до ШІ.")
    allowed_ids = {item["id"] for item in items}
    payload = {
        "model": settings.OPENAI_RSS_SELECTION_MODEL,
        "store": False,
        "reasoning": {"effort": "none"},
        "instructions": (
            ""
        ),
        "input": json.dumps([
            {"id": item["id"], "title": strip_tags(str(item.get("title") or ""))[:500],
             "description": strip_tags(str(item.get("description") or ""))[:2000]}
            for item in items
        ], ensure_ascii=False),
        "max_output_tokens": 2048,
        "text": {"format": {
            "type": "json_schema", "name": "rss_topic_selection", "strict": True,
            "schema": {
                "type": "object", "additionalProperties": False,
                "properties": {"selected_ids": {"type": "array", "maxItems": RSS_AI_SELECTION_LIMIT, "items": {
                    "type": "integer", "enum": sorted(allowed_ids),
                }}},
                "required": ["selected_ids"],
            },
        }},
    }
    payload = apply_prompt('rss_selection', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}", "Content-Type": "application/json"},
            json=payload,
            timeout=max(1, min(settings.OPENAI_REQUEST_TIMEOUT, 45)),
        )
        response.raise_for_status()
        data = response.json()
        if data.get("status") not in (None, "completed"):
            raise ValueError("Incomplete classification")
        result = json.loads(extract_output_text(data))
        if not isinstance(result, dict) or set(result) != {"selected_ids"}:
            raise ValueError("Invalid selection object")
        selected = result["selected_ids"]
        if (not isinstance(selected, list) or len(selected) > len(items)
                or any(type(value) is not int or value not in allowed_ids for value in selected)):
            raise ValueError("Invalid selected IDs")
    except requests.Timeout as error:
        raise SyntaxControlError("ШІ не встиг обробити новини. Спробуйте ще раз; відмітки не змінено.") from error
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, SyntaxControlError) as error:
        raise SyntaxControlError("Не вдалося отримати коректний відбір від ШІ. Відмітки не змінено.") from error
    selected_set = set(selected) | {item["id"] for item in items if rss_priority_headline(item.get("title"))}
    return [item["id"] for item in items if item["id"] in selected_set]


LOWERCASE_NEWS_TERMS = (
    "росія", "росії", "рф", "білорусь", "кремль", "москва", "мінськ",
    "путін", "лукашенко", "іран", "тегеран",
)

RUSSIAN_ADMINISTRATIVE_UNITS = (
    "адигея", "алтай", "башкортостан", "бурятія", "дагестан", "інгушетія",
    "кабардино-балкарія", "калмикія", "карачаєво-черкесія", "карелія", "комі",
    "марій ел", "мордовія", "саха", "якутія", "північна осетія", "татарстан",
    "тива", "удмуртія", "хакасія", "чечня", "чувашія",
    "алтайський край", "забайкальський край", "камчатський край", "краснодарський край",
    "красноярський край", "пермський край", "приморський край", "ставропольський край",
    "хабаровський край",
    "амурська область", "архангельська область", "астраханська область",
    "бєлгородська область", "брянська область", "владимирська область",
    "волгоградська область", "вологодська область", "воронезька область",
    "івановська область", "іркутська область", "калінінградська область",
    "калузька область", "кемеровська область", "кіровська область", "костромська область",
    "курганська область", "курська область", "ленінградська область", "липецка область",
    "магаданська область", "московська область", "мурманська область",
    "нижньогородська область", "новгородська область", "новосибірська область",
    "омська область", "оренбурзька область", "орловська область", "пензенська область", "пензенській області", "пензенської області",
    "псковська область", "ростовська область", "рязанська область", "самарська область",
    "саратовська область", "сахалінська область", "свердловська область",
    "смоленська область", "тамбовська область", "тверська область", "томська область",
    "тульська область", "тюменська область", "ульяновська область", "челябінська область",
    "ярославська область",
    "єврейська автономна область", "ненецький автономний округ",
    "ханти-мансійський автономний округ", "чукотський автономний округ",
    "ямало-ненецький автономний округ", "санкт-петербург", "севастополь",
)

RUSSIAN_SETTLEMENTS = (
    "абакан", "анадир", "анапа", "архангельськ", "астрахань", "барнаул",
    "бєлгород", "біробіджан", "благовєщенськ", "брянськ", "владивосток",
    "владикавказ", "владимир", "волгоград", "вологда", "воронеж", "грозний",
    "єкатеринбург", "іваново", "іжевськ", "іркутськ", "йошкар-ола", "казань",
    "калінінград", "калуга", "кемерово", "кіров", "кострома", "краснодар",
    "красноярськ", "курган", "курськ", "липецк", "магадан", "майкоп", "махачкала",
    "мурманськ", "нальчик", "нар'ян-мар", "нижній новгород", "новгород", "новосибірськ",
    "омськ", "орел", "оренбург", "пенза", "перм", "петрозаводськ",
    "петропавловськ-камчатський", "псков", "ростов-на-дону", "рязань", "салехард",
    "самара", "саранськ", "саратов", "смоленськ", "ставрополь", "сиктивкар",
    "тамбов", "твер", "томськ", "тула", "тюмень", "улан-уде", "ульяновськ",
    "уфа", "уфі", "люберці", "люберцях", "хабаровськ", "ханти-мансійськ", "чебоксари", "челябінськ", "череповець",
    "черкеськ", "чита", "еліста", "южно-сахалінськ", "якутськ", "ярославль",
)

RUSSIAN_OFFICIAL_NAMES = (
    "володимир путін", "дмитро пєсков", "сергій лавров", "сергій шойгу",
    "андрей білоусов", "микола патрушев", "дмитро медведєв", "валерій герасимов",
    "олександр бортников", "сергій наришкін", "віктор золотов", "михайло мішустін",
    "в'ячеслав володін", "валентина матвієнко", "сергій собянін", "олександр бєглов",
    "марат хуснуллін", "денис мантуров", "олександр новак", "юрий ушаков",
)





OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "sentence_summary": {"type": "string"},
        "paragraph_summary": {"type": "string"},
        "corrections": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "field": {
                        "type": "string",
                        "enum": ["title", "sentence_summary", "paragraph_summary"],
                    },
                    "before": {"type": "string", "maxLength": 180},
                    "after": {"type": "string", "maxLength": 180},
                    "reason": {"type": "string", "maxLength": 240},
                },
                "required": ["field", "before", "after", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "sentence_summary", "paragraph_summary", "corrections"],
    "additionalProperties": False,
}

GENERATED_NEWS_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "sentence_summary": {"type": "string"},
        "paragraph_summary": {"type": "string"},
    },
    "required": ["title", "sentence_summary", "paragraph_summary"],
    "additionalProperties": False,
}

FIELD_TEXT_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "corrections": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {
                    "before": {"type": "string", "maxLength": 180},
                    "after": {"type": "string", "maxLength": 180},
                    "reason": {"type": "string", "maxLength": 240},
                },
                "required": ["before", "after", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["text", "corrections"],
    "additionalProperties": False,
}


FINAL_NEWS_VARIANT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 250},
        "sentence_summary": {"type": "string", "maxLength": 500},
        "paragraph_summary": {"type": "string", "maxLength": 600},
    },
    "required": ["title", "sentence_summary", "paragraph_summary"],
    "additionalProperties": False,
}


EVENT_TIME_RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "maxLength": 10},
        "start_hour": {"type": "integer", "minimum": -1, "maximum": 23},
        "end_hour": {"type": "integer", "minimum": -1, "maximum": 23},
        "precision": {
            "type": "string",
            "enum": ["exact", "approximate", "range", "unknown"],
        },
        "timezone": {"type": "string", "maxLength": 50},
    },
    "required": ["date", "start_hour", "end_hour", "precision", "timezone"],
    "additionalProperties": False,
}


NEWS_DUPLICATE_SCHEMA = {
    "type": "object",
    "properties": {
        "duplicates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "article_id": {"type": "integer"},
                    "pasted_fragment": {"type": "string", "maxLength": 500},
                    "explanation": {"type": "string", "maxLength": 700},
                },
                "required": ["article_id", "pasted_fragment", "explanation"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["duplicates"],
    "additionalProperties": False,
}


def normalize_editorial_style(text):
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", str(text or ""))
    lowercase_terms = sorted(
        LOWERCASE_NEWS_TERMS + RUSSIAN_ADMINISTRATIVE_UNITS + RUSSIAN_SETTLEMENTS + RUSSIAN_OFFICIAL_NAMES,
        key=len,
        reverse=True,
    )
    for term in lowercase_terms:
        text = re.sub(
            rf"(?<!\w){re.escape(term)}(?!\w)",
            lambda match: match.group(0).lower(),
            text,
            flags=re.IGNORECASE,
        )

    russian_place_pattern = re.compile(
        r"\b(місто|село|селище|область|край)\s+([А-ЯІЇЄҐ][\w'’\-]*(?:\s+[А-ЯІЇЄҐ][\w'’\-]*){0,4})(?=\s+(?:в|у|на|біля|поблизу|під)\s+(?:росії|рф)\b)",
        flags=re.IGNORECASE,
    )
    text = russian_place_pattern.sub(lambda match: f"{match.group(1)} {match.group(2).lower()}", text)

    russian_region_case_pattern = re.compile(
        r"\b([А-ЯІЇЄҐ][а-яіїєґ'’\-]+(?:ська|ській|ської|ський|ському|ського|цька|цькій|цької|цький|цькому|цького|зька|зькій|зької|зький|зькому|зького)\s+(?:область|області|край|краю|краї))\b",
    )
    text = russian_region_case_pattern.sub(lambda match: match.group(1).lower(), text)

    russian_official_pattern = re.compile(
        r"\b((?:президент|голова|глава|міністр|прем'єр|прем’єр|віцепрем'єр|віцепрем’єр|секретар|радник|речник|спікер|губернатор|мер|директор|керівник|заступник|командувач|начальник)(?:\s+[а-яіїєґ'’\-]+){0,5}\s+(?:росії|рф|кремля|мзс росії|міноборони росії|думи|радбезу рф)\s+)([А-ЯІЇЄҐ][\w'’\-]+(?:\s+[А-ЯІЇЄҐ][\w'’\-]+){0,2})",
        flags=re.IGNORECASE,
    )
    text = russian_official_pattern.sub(lambda match: f"{match.group(1)}{match.group(2).lower()}", text)
    quote_open = True

    def replace_quote(match):
        nonlocal quote_open
        replacement = "«" if quote_open else "»"
        quote_open = not quote_open
        return replacement

    return re.sub(r'["«»‹›\u201c\u201d\u201e\u201f]', replace_quote, text).strip()


def normalize_paragraph_points(text):
    normalized_lines = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^\s*[-•]\s+", "", line).strip()
        if line:
            normalized_lines.append(line)
    return "\n".join(normalized_lines)




def normalize_title_variants(text):
    normalized_lines = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
        if line:
            normalized_lines.append(line)
    return "\n".join(normalized_lines)


def extract_output_text(response_data):
    for item in response_data.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text" and content.get("text"):
                return content["text"]
    raise SyntaxControlError("Сервіс ШІ не повернув виправленого тексту.")


def find_duplicate_news(pasted_text, displayed_articles):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    allowed_ids = {int(article["id"]) for article in displayed_articles}
    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": (
            ""
        ),
        "input": json.dumps(
            {
                "pasted_news": str(pasted_text or "").strip(),
                "displayed_news": displayed_articles,
            },
            ensure_ascii=False,
        ),
        "max_output_tokens": settings.OPENAI_SYNTAX_MAX_OUTPUT_TOKENS,
        "text": {
            "verbosity": "low",
            "format": {
                "type": "json_schema",
                "name": "news_duplicate_comparison",
                "strict": True,
                "schema": NEWS_DUPLICATE_SCHEMA,
            },
        },
    }
    payload = apply_prompt('duplicates', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except requests.Timeout as error:
        raise SyntaxControlError("Сервіс ШІ не встиг порівняти новини.") from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося порівняти новини: {error}") from error

    duplicates = []
    seen_ids = set()
    for item in result.get("duplicates", []):
        article_id = item.get("article_id")
        if article_id not in allowed_ids or article_id in seen_ids:
            continue
        explanation = str(item.get("explanation", "")).strip()
        explanation_lower = explanation.casefold()
        non_duplicate_markers = (
            "не повтор",
            "не є повтором",
            "це не дубль",
            "не дубль",
            "події різні",
            "подія різна",
            "країни різні",
            "обставини різні",
            "ситуації різні",
            "спільний лише",
            "спільна лише",
            "лише загальний контекст",
            "лише загальна тема",
            "тому не повтор",
            "тому не є повтором",
        )
        if any(marker in explanation_lower for marker in non_duplicate_markers):
            continue
        seen_ids.add(article_id)
        duplicates.append(
            {
                "article_id": article_id,
                "pasted_fragment": str(item.get("pasted_fragment", "")).strip()[:500],
                "explanation": explanation[:700],
            }
        )
    return duplicates


def research_event_time(source_url, title, short_description):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": (
            ""
        ),
        "input": json.dumps(
            {
                "source_url": str(source_url or "").strip(),
                "title": str(title or "").strip()[:1000],
                "short_description": str(short_description or "").strip()[:2000],
                "current_time": timezone.now().isoformat(),
            },
            ensure_ascii=False,
        ),
        "tools": [{"type": "web_search", "search_context_size": "medium"}],
        "tool_choice": "required",
        "include": ["web_search_call.action.sources"],
        "max_output_tokens": 1000,
        "text": {
            "verbosity": "low",
            "format": {
                "type": "json_schema",
                "name": "event_time_research",
                "strict": True,
                "schema": EVENT_TIME_RESEARCH_SCHEMA,
            },
        },
    }
    payload = apply_prompt('event_time', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except requests.Timeout as error:
        raise SyntaxControlError("Сервіс ШІ не встиг знайти час події в інтернеті.") from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося знайти час події в інтернеті: {error}") from error

    precision = result.get("precision")
    event_date = str(result.get("date", "")).strip()
    start_hour = result.get("start_hour", -1)
    end_hour = result.get("end_hour", -1)
    if precision == "unknown" or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", event_date):
        return ""
    if not isinstance(start_hour, int) or start_hour < 0 or start_hour > 23:
        return ""

    timezone_label = str(result.get("timezone", "")).strip()[:50]
    timezone_suffix = f" ({timezone_label})" if timezone_label else ""
    if precision == "range":
        if not isinstance(end_hour, int) or end_hour < 0 or end_hour > 23:
            return ""
        return f"{event_date} {start_hour:02d}:00-{end_hour:02d}:00{timezone_suffix}"
    if precision == "approximate":
        return f"{event_date} близько {start_hour:02d}:00{timezone_suffix}"
    if precision == "exact":
        return f"{event_date} {start_hour:02d}:00{timezone_suffix}"
    return ""


def run_syntax_control(fields, presentation=False):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    payload = {
        "model": settings.OPENAI_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": "",
        "input": json.dumps(fields, ensure_ascii=False),
        "max_output_tokens": settings.OPENAI_SYNTAX_MAX_OUTPUT_TOKENS,
        "text": {
            "verbosity": "low",
            "format": {
                "type": "json_schema",
                "name": "syntax_control",
                "strict": True,
                "schema": presentation_text_schema(OUTPUT_SCHEMA) if presentation else OUTPUT_SCHEMA,
            }
        },
    }
    payload = apply_prompt('syntax_presentation' if presentation else 'syntax', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося виконати синтаксичний контроль: {error}") from error

    field_names = ("title", "paragraph_summary") if presentation else ("title", "sentence_summary", "paragraph_summary")
    corrected_fields = {}
    corrections = [
        {
            "field": correction.get("field", ""),
            "before": str(correction.get("before", "")),
            "after": str(correction.get("after", "")),
            "reason": str(correction.get("reason", "")),
        }
        for correction in result.get("corrections", [])
        if correction.get("field") in field_names
    ]

    for field in field_names:
        ai_text = str(result.get(field, ""))
        normalized_text = normalize_editorial_style(ai_text)
        if field == "title":
            normalized_text = normalize_title_variants(normalized_text)
        elif field == "paragraph_summary":
            normalized_text = normalize_paragraph_points(normalized_text)
        corrected_fields[field] = normalized_text
        if normalized_text != ai_text:
            corrections.append(
                {
                    "field": field,
                    "before": ai_text,
                    "after": normalized_text,
                    "reason": "Застосовано обов'язкові редакційні правила щодо регістру, тире або лапок.",
                }
            )

    return {"fields": corrected_fields, "corrections": corrections}


def normalize_field_text(field_name, text):
    normalized_text = normalize_editorial_style(text)
    if field_name == "title":
        return normalize_title_variants(normalized_text)
    if field_name == "paragraph_summary":
        return normalize_paragraph_points(normalized_text)
    return normalized_text


def run_field_text_action(field_name, text, action):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    action_instructions = {"translate", "syntax", "shorten"}
    if action not in action_instructions:
        raise SyntaxControlError("Невідома дія ШІ.")

    target_characters = max(1, round(len(text.strip()) * 0.85)) if action == "shorten" else None


    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": "",
        "input": json.dumps(
            {
                "field": field_name,
                "action": action,
                "text": text,
                "target_characters": target_characters,
            },
            ensure_ascii=False,
        ),
        "max_output_tokens": settings.OPENAI_SYNTAX_MAX_OUTPUT_TOKENS,
        "text": {
            "verbosity": "low",
            "format": {
                "type": "json_schema",
                "name": "field_text_action",
                "strict": True,
                "schema": FIELD_TEXT_SCHEMA,
            }
        },
    }
    payload = apply_prompt('field_' + action, payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except requests.Timeout as error:
        raise SyntaxControlError(
            "Сервіс ШІ не встиг обробити текст. Спробуйте ще раз або скоротіть поле вручну на кілька речень."
        ) from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося обробити текст поля: {error}") from error

    ai_text = str(result.get("text", ""))
    normalized_text = normalize_field_text(field_name, ai_text)
    corrections = [
        {
            "before": str(correction.get("before", "")),
            "after": str(correction.get("after", "")),
            "reason": str(correction.get("reason", "")),
        }
        for correction in result.get("corrections", [])
    ]
    if normalized_text != ai_text:
        corrections.append(
            {
                "before": ai_text,
                "after": normalized_text,
                "reason": "Застосовано обов'язкові редакційні правила щодо регістру, тире або лапок.",
            }
        )
    return {"text": normalized_text, "corrections": corrections}


def make_final_news_variant(title, sentence_summary, paragraph_summary, paragraph_limit=600, presentation=False):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    title_variants = [
        line.strip()
        for line in normalize_title_variants(title).splitlines()
        if line.strip()
    ]
    if not title_variants:
        raise SyntaxControlError("Поле «Заголовок» порожнє.")
    if not str(paragraph_summary or "").strip():
        raise SyntaxControlError("Поле «Короткий опис в абзаці» порожнє.")


    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": "",
        "input": json.dumps(
            {
                "title_variants": title_variants[:6],
                "sentence_summary": str(sentence_summary or "").strip()[:1000],
                "paragraph_summary": str(paragraph_summary or "").strip()[:10000],
                "paragraph_limit": paragraph_limit,
                "paragraph_min_length": 300,
            },
            ensure_ascii=False,
        ),
        "max_output_tokens": 1200,
        "text": {
            "verbosity": "low",
            "format": {
                "type": "json_schema",
                "name": "final_news_variant",
                "strict": True,
                "schema": presentation_text_schema(FINAL_NEWS_VARIANT_SCHEMA) if presentation else FINAL_NEWS_VARIANT_SCHEMA,
            },
        },
    }
    payload = apply_prompt('final_presentation' if presentation else 'final', payload)
    if presentation:
        input_fields = json.loads(payload["input"])
        input_fields.pop("sentence_summary", None)
        payload["input"] = json.dumps(input_fields, ensure_ascii=False)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except requests.Timeout as error:
        raise SyntaxControlError("Сервіс ШІ не встиг зробити кінцевий варіант.") from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося зробити кінцевий варіант: {error}") from error

    final_title = normalize_field_text("title", result.get("title", "")).splitlines()[0].strip()
    final_sentence = normalize_field_text("sentence_summary", result.get("sentence_summary", ""))
    final_paragraph = normalize_field_text("paragraph_summary", result.get("paragraph_summary", ""))
    if len(final_paragraph) > paragraph_limit:
        final_paragraph = final_paragraph[:paragraph_limit].rsplit(" ", 1)[0].strip() or final_paragraph[:paragraph_limit].strip()
    if not final_title or (not presentation and not final_sentence) or not final_paragraph:
        raise SyntaxControlError("Сервіс ШІ повернув порожній кінцевий варіант.")
    if len(final_paragraph) < 300:
        raise SyntaxControlError(
            "Сервіс ШІ повернув опис в абзаці коротший за 300 символів. Повторіть фіналізацію."
        )
    fields = {
        "title": final_title[:250],
        "sentence_summary": final_sentence[:500],
        "paragraph_summary": final_paragraph[:paragraph_limit],
    }

    if presentation:
        fields.pop("sentence_summary", None)
    return fields


def translate_rss_title_to_ukrainian(title):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": (
            ""
        ),
        "input": str(title or "").strip(),
        "max_output_tokens": 300,
        "text": {"verbosity": "low"},
    }
    payload = apply_prompt('rss_title', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        translated = extract_output_text(response.json())
    except requests.Timeout as error:
        raise SyntaxControlError("Сервіс ШІ не встиг перекласти заголовок.") from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося перекласти заголовок: {error}") from error

    translated = str(translated or "").strip().strip("\"'«»“”")
    return normalize_editorial_style(translated)[:500]


def rate_news_importance(title, text, created_at=None):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "reasoning": {"effort": "none"},
        "instructions": (
            ""
        ),
        "input": json.dumps(
            {
                "title": str(title or "").strip()[:1000],
                "text": str(text or "").strip()[:12000],
            },
            ensure_ascii=False,
        ),
        "max_output_tokens": 20,
        "text": {"verbosity": "low"},
    }
    payload = apply_prompt('importance', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        raw_rating = extract_output_text(response.json())
    except requests.Timeout as error:
        raise SyntaxControlError("Сервіс ШІ не встиг оцінити новину.") from error
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося оцінити новину: {error}") from error

    rating_text = str(raw_rating or "").strip()
    if not re.fullmatch(r"\d{1,2}", rating_text):
        raise SyntaxControlError("Сервіс ШІ повернув некоректний рейтинг.")
    rating = int(rating_text)
    if rating < 1 or rating > 10:
        raise SyntaxControlError("Сервіс ШІ повернув рейтинг поза межами 1-10.")
    return rating


def generate_news_fields(source_url, article_text, presentation=False):
    if not settings.OPENAI_API_KEY:
        raise SyntaxControlError("На сервері не налаштовано OPENAI_API_KEY.")

    payload = {
        "model": settings.OPENAI_NEWS_MODEL,
        "instructions": "",
        "input": json.dumps(
            {"source_url": source_url, "article_text": article_text},
            ensure_ascii=False,
        ),
        "text": {
            "format": {
                "type": "json_schema",
                "name": "generated_news_fields",
                "strict": True,
                "schema": presentation_text_schema(GENERATED_NEWS_SCHEMA) if presentation else GENERATED_NEWS_SCHEMA,
            }
        },
    }
    payload = apply_prompt('generate_presentation' if presentation else 'generate', payload)
    try:
        response = requests.post(
            settings.OPENAI_RESPONSES_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=settings.OPENAI_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = json.loads(extract_output_text(response.json()))
    except (requests.RequestException, ValueError, KeyError) as error:
        raise SyntaxControlError(f"Не вдалося обробити новину за посиланням: {error}") from error

    generated_fields = {
        field: normalize_editorial_style(result.get(field, ""))
        for field in (("title", "paragraph_summary") if presentation else ("title", "sentence_summary", "paragraph_summary"))
    }
    generated_fields["title"] = normalize_title_variants(generated_fields["title"])
    generated_fields["paragraph_summary"] = normalize_paragraph_points(
        generated_fields["paragraph_summary"]
    )
    return generated_fields














def presentation_text_schema(schema):
    """Remove the unused summary from a copy; leave main-journal schemas intact."""
    import copy
    result = copy.deepcopy(schema)
    def visit(value):
        if isinstance(value, dict):
            value.get("properties", {}).pop("sentence_summary", None)
            for key in ("required", "enum"):
                if key in value:
                    value[key] = [item for item in value[key] if item != "sentence_summary"]
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(result)
    return result


def presentation_instructions(text):
    return "\n".join(line for line in text.splitlines()
                     if "sentence_summary" not in line
                     and "одному реченні" not in line and "1-2 реченнях" not in line) + (
        "\nЦе новина для презентації. Опрацьовуй лише title і paragraph_summary. "
        "Не створюй країну чи окремий опис одним реченням.")
