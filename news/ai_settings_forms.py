from django import forms
from django.core.exceptions import ValidationError

from news.ai_prompt_catalog import DEFAULTS, model_choices
from news.services.ai_prompts import validate_prompt


class AIPromptForm(forms.Form):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    model_name = forms.ChoiceField(label="Модель ШІ", choices=(), widget=forms.Select(attrs={"class": "form-select"}))
    system_prompt = forms.CharField(label="Системний промпт", strip=False, max_length=100000,
        widget=forms.Textarea(attrs={"class": "form-control ai-prompt-text", "rows": 10, "spellcheck": "false"}))
    user_template = forms.CharField(label="Користувацький шаблон", strip=False, max_length=100000,
        widget=forms.Textarea(attrs={"class": "form-control ai-prompt-text", "rows": 6, "spellcheck": "false"}))

    def __init__(self, *args, prompt, **kwargs):
        self.prompt = prompt
        kwargs.setdefault("auto_id", "id_" + prompt.operation_key + "_%s")
        super().__init__(*args, **kwargs)
        self.fields["model_name"].choices = model_choices()
        if not self.is_bound:
            self.initial.update({name: getattr(prompt, name) for name in self.fields})

    def clean(self):
        cleaned = super().clean()
        if all(name in cleaned for name in ("system_prompt", "user_template", "model_name")):
            try:
                validate_prompt(DEFAULTS[self.prompt.operation_key], **{name: cleaned[name] for name in ("system_prompt", "user_template", "model_name")})
            except ValidationError as error:
                raise forms.ValidationError(error.messages)
        return cleaned
