from django.core.exceptions import PermissionDenied
from django.db import transaction

from news.ai_prompt_catalog import DEFAULTS
from news.services.ai_prompts import validate_prompt


class PromptConflict(Exception):
    pass


class AIPromptModule:
    def __init__(self, obj, user):
        self.obj, self.user = obj, user

    @transaction.atomic
    def save(self, version, values=None, reset=False):
        from news.models import AIPrompt, AIPromptRevision
        if not self.user.is_superuser:
            raise PermissionDenied
        prompt = AIPrompt.objects.select_for_update().get(pk=self.obj.pk)
        if prompt.version != version:
            raise PromptConflict("Промпт уже змінено в іншій вкладці. Збережіть свій текст окремо та оновіть сторінку.")
        if reset:
            values = {"system_prompt": prompt.original_system_prompt,
                "user_template": prompt.original_user_template, "model_name": prompt.original_model_name}
        validate_prompt(DEFAULTS[prompt.operation_key], **values)
        for name in ("system_prompt", "user_template", "model_name"):
            setattr(prompt, name, values[name])
        prompt.version += 1
        prompt.updated_by = self.user
        prompt.save(update_fields=("system_prompt", "user_template", "model_name", "version", "updated_by", "updated_at"))
        AIPromptRevision.objects.create(prompt=prompt, version=prompt.version, system_prompt=prompt.system_prompt,
            user_template=prompt.user_template, model_name=prompt.model_name, created_by=self.user,
            action="reset" if reset else "save")
        return prompt
