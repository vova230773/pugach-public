"""Email-confirmed profile password changes using Django's reset machinery."""
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, PasswordResetConfirmView
from django.core.mail import get_connection, send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode


class ProfilePasswordTokenGenerator(PasswordResetTokenGenerator):
    key_salt = "users.profile-password-change"

    def _make_hash_value(self, user, timestamp):
        return super()._make_hash_value(user, timestamp) + str(user.is_active)

    def check_token(self, user, token):
        return bool(user and user.is_active and user.has_usable_password() and super().check_token(user, token))


profile_password_tokens = ProfilePasswordTokenGenerator()


def send_profile_password_email(user):
    # Never derive a credential link's origin or recipient from submitted fields
    # or the request Host header. Use the existing canonical signup origin.
    origin = settings.REGISTRATION_PUBLIC_URL.rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.query or parsed.fragment:
        raise ValueError("Canonical HTTPS mail origin is not configured")
    link = origin + reverse("user:profile_password_confirm", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": profile_password_tokens.make_token(user),
    })
    body = render_to_string("profile_password_email.txt", {"confirmation_url": link})
    with get_connection(timeout=15) as connection:
        sent = send_mail(
            "Підтвердження зміни пароля", body, settings.DEFAULT_FROM_EMAIL,
            [user.email], connection=connection, fail_silently=False,
        )
    if sent != 1:
        raise RuntimeError("Password confirmation email was not accepted")


class ProfilePasswordConfirmView(PasswordResetConfirmView):
    template_name = "password_reset_form.html"
    token_generator = profile_password_tokens
    success_url = reverse_lazy("user:profile_password_done")

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        return user if user and user.is_active and user.has_usable_password() else None

    def form_valid(self, form):
        # A second concurrent POST must not reuse a token checked before the
        # first request changed the password. Also avoid saving stale user data.
        with transaction.atomic():
            current = get_user_model().objects.select_for_update().get(pk=self.user.pk)
            token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
            if not self.token_generator.check_token(current, token):
                self.validlink = False
                return self.render_to_response(self.get_context_data())
            self.user = current
            form.user = current
            return super().form_valid(form)
