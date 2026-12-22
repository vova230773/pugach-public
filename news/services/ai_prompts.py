import json
import logging
import re
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction

from news.ai_prompt_catalog import DEFAULTS, model_choices

logger = logging.getLogger(__name__)
TOKEN = re.compile(r"\$\{([^}]*)\}")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def template_variables(template):
    names = set()
    for match in TOKEN.finditer(template):
        name = match.group(1).strip()
        if not IDENTIFIER.fullmatch(name):
            raise ValidationError("Некоректна змінна шаблону: ${" + match.group(1) + "}.")
        names.add(name)
    if "${" in TOKEN.sub("", template):
        raise ValidationError("Незавершена змінна шаблону. Використовуйте ${назва_змінної}.")
    return names


def render_template(template, context, json_values=False):
    template_variables(template)
    def substitute(match):
        name = match.group(1).strip()
        if name not in context:
            raise ValidationError("Невідома змінна: " + name + ".")
        value = context[name]
        return json.dumps(value, ensure_ascii=False) if json_values else (str(value) if value is not None else "")
    return TOKEN.sub(substitute, template)


def validate_prompt(definition, system_prompt, user_template, model_name):
    if not system_prompt.strip() or not user_template.strip():
        raise ValidationError("Заповніть системний промпт і користувацький шаблон.")
    if model_name not in dict(model_choices()):
        raise ValidationError("Оберіть модель із доступного списку.")
    allowed = {item["name"] for item in definition["variables"]}
    used = template_variables(system_prompt) | template_variables(user_template)
    if used - allowed:
        raise ValidationError("Невідомі змінні: " + ", ".join(sorted(used - allowed)) + ".")
    missing = {item["name"] for item in definition["variables"] if item.get("required")} - used
    if missing:
        raise ValidationError("Відсутні обов’язкові змінні: " + ", ".join(sorted(missing)) + ".")
    if definition["input_kind"] != "text":
        context = {name: "Перевірка: \"лапки\", $ і {JSON}\nНовий рядок" for name in allowed}
        context.update(fields={}, items=[])
        try:
            value = json.loads(render_template(user_template, context, json_values=True))
        except (ValueError, TypeError) as error:
            raise ValidationError("Шаблон має формувати коректний JSON. Змінні ${...} вставляйте без додаткових лапок.") from error
        expected = list if definition["input_kind"] == "json_array" else dict
        if not isinstance(value, expected):
            raise ValidationError("Збережіть структуру JSON початкового користувацького шаблону.")


def apply_prompt(operation_key, payload):
    """No process cache: the next request sees the last committed revision."""
    from news.models import AIPrompt
    definition = DEFAULTS[operation_key]
    try:
        prompt = AIPrompt.objects.filter(operation_key=operation_key).first()
        if prompt is None:
            logger.warning("AI prompt missing; using original prompt for %s", operation_key)
    except DatabaseError:
        logger.warning("AI prompt storage unavailable; using original prompt for %s", operation_key)
        prompt = None
    if prompt is None:
        prompt = SimpleNamespace(**definition)
    if definition["input_kind"] == "text":
        context = {"title": payload["input"]}
    else:
        value = json.loads(payload["input"])
        context = {"items": value} if operation_key == "rss_selection" else ({"fields": value} if operation_key.startswith("syntax") else value)
    updated = dict(payload)
    updated["model"] = prompt.model_name
    updated["instructions"] = render_template(prompt.system_prompt, context)
    updated["input"] = render_template(prompt.user_template, context, json_values=definition["input_kind"] != "text")
    return updated


@transaction.atomic
def initialize_prompts():
    from news.models import AIPrompt, AIPromptRevision
    created = 0
    for key, definition in DEFAULTS.items():
        prompt, new = AIPrompt.objects.get_or_create(operation_key=key, defaults={
            **{k: v for k, v in definition.items() if k != "operation_key"},
            "original_system_prompt": definition["system_prompt"],
            "original_user_template": definition["user_template"],
            "original_model_name": definition["model_name"],
        })
        if new:
            AIPromptRevision.objects.create(prompt=prompt, version=1, system_prompt=prompt.system_prompt,
                user_template=prompt.user_template, model_name=prompt.model_name, action="seed")
            created += 1
    return created
