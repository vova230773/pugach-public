from django.contrib.auth.password_validation import (
    MinimumLengthValidator,
    NumericPasswordValidator,
)
from django.core.exceptions import ValidationError


class UkrainianMinimumLengthValidator(MinimumLengthValidator):
    def validate(self, password, user=None):
        if len(password) < self.min_length:
            raise ValidationError(
                f"Цей пароль занадто короткий. Він має містити щонайменше {self.min_length} символів.",
                code="password_too_short",
            )

    def get_help_text(self):
        return f"Ваш пароль має містити щонайменше {self.min_length} символів."


class UkrainianNumericPasswordValidator(NumericPasswordValidator):
    def validate(self, password, user=None):
        if password.isdigit():
            raise ValidationError(
                "Цей пароль повністю складається з цифр.",
                code="password_entirely_numeric",
            )

    def get_help_text(self):
        return "Ваш пароль не може повністю складатися лише з цифр."
