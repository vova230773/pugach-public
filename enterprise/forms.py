from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import OperationalError, ProgrammingError

from enterprise.models import EnterpriseDatabase, InformationBase


def available_database_aliases():
    aliases = set(settings.DATABASES.keys())
    try:
        aliases.update(
            EnterpriseDatabase.objects.filter(is_active=True).values_list("alias", flat=True)
        )
    except (OperationalError, ProgrammingError):
        pass
    return sorted(aliases)


class InformationBaseForm(forms.ModelForm):
    class Meta:
        model = InformationBase
        fields = ("display_name", "database_alias", "is_active", "sort_order")
        widgets = {
            "display_name": forms.TextInput(attrs={"class": "form-control", "autofocus": True}),
            "database_alias": forms.Select(attrs={"class": "form-select"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "sort_order": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aliases = available_database_aliases()
        choices = [(alias, alias) for alias in aliases]
        self.fields["database_alias"].choices = choices
        self.fields["database_alias"].widget.choices = choices

    def clean_database_alias(self):
        database_alias = self.cleaned_data["database_alias"]
        if database_alias not in available_database_aliases():
            raise forms.ValidationError("Оберіть базу з налаштованих Django database aliases.")
        return database_alias


class EnterpriseDatabaseCreateForm(forms.Form):
    display_name = forms.CharField(
        label="Назва бази",
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control", "autofocus": True}),
    )
    alias = forms.SlugField(
        label="Alias",
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Наприклад: company_2026"}),
        help_text="Латиниця, цифри, дефіс або підкреслення. Цей alias з'явиться у полі вибору бази.",
    )

    def clean_alias(self):
        alias = self.cleaned_data["alias"]
        if alias == "default":
            raise ValidationError("Alias default вже використовується основною базою Django.")
        if alias in settings.DATABASES or EnterpriseDatabase.objects.filter(alias=alias).exists():
            raise ValidationError("Такий alias вже існує.")
        return alias
