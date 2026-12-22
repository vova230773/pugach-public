from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserChangeForm, UserCreationForm
from django.core.validators import validate_email

from users.models import User


class UserLoginForm(AuthenticationForm):
    class Meta:
        model = User
        fields = ["username", "password"]


class UserRegistrationForm(UserCreationForm):
    first_name = forms.CharField()
    last_name = forms.CharField()
    username = forms.CharField()
    email = forms.EmailField()
    password1 = forms.CharField()
    password2 = forms.CharField()

    class Meta:
        model = User
        fields = (
            "first_name",
            "last_name",
            "username",
            "email",
            "password1",
            "password2",
        )

    def clean_email(self):
        from users.registration_security import email_allowed
        email = self.cleaned_data["email"].strip()
        if not email_allowed(email):
            raise forms.ValidationError("Реєстрація з цією поштовою службою недоступна.")
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Цю email-адресу вже використано. Увійдіть або відновіть пароль.")
        return email


class ProfileForm(UserChangeForm):
    image = forms.ImageField(required=False)
    first_name = forms.CharField()
    last_name = forms.CharField()
    username = forms.CharField()
    email = forms.EmailField()
    inn = forms.CharField(required=False)

    class Meta:
        model = User
        fields = (
            "image",
            "first_name",
            "last_name",
            "username",
            "inn",
            "email",
        )

    def clean_inn(self):
        return self.cleaned_data.get("inn") or None


class ProfilePasswordEmailForm(forms.Form):
    old_password = forms.CharField(
        label="Поточний пароль", strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
    )

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_old_password(self):
        password = self.cleaned_data["old_password"]
        if not self.user.is_active or not self.user.check_password(password):
            raise forms.ValidationError("Поточний пароль введено неправильно.")
        return password

    def clean(self):
        cleaned = super().clean()
        try:
            validate_email(self.user.email)
        except forms.ValidationError:
            raise forms.ValidationError("Спочатку вкажіть і збережіть коректний email у профілі.")
        return cleaned
