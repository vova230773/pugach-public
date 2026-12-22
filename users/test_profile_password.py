from datetime import datetime, timedelta
import re
from smtplib import SMTPException
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from users.password_change import ProfilePasswordConfirmView, profile_password_tokens, send_profile_password_email


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    REGISTRATION_PUBLIC_URL="https://example.com",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ProfilePasswordTests(TestCase):
    old_password = "OldValidPassword472!"
    new_password = "BrandNewPassword918!"

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="profile-owner", password=self.old_password, email="owner@example.com",
            first_name="Олена", last_name="Тестова",
        )
        self.other = get_user_model().objects.create_user(username="other-owner", password="OtherPassword852!", email="other@example.com")
        self.client.force_login(self.user)
        self.request_url = reverse("user:profile_password_request")

    def request_change(self, **extra):
        return self.client.post(self.request_url, {"old_password": self.old_password, **extra})

    def email_path(self):
        return urlsplit(re.search(r"https://[^\s]+", mail.outbox[-1].body)[0]).path

    def ready_confirmation(self, client=None):
        client = client or Client()
        response = client.get(self.email_path(), follow=True)
        self.assertTrue(response.context["validlink"])
        return client, response.request["PATH_INFO"]

    def test_profile_has_independent_password_form_and_shared_uk_file_input(self):
        response = self.client.get(reverse("user:profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="profile-password-change"')
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertContains(response, "owner@example.com")
        self.assertContains(response, "js/file-input-uk.js")
        self.assertContains(response, "css/file-input-uk.css")

    def test_email_only_to_saved_address_password_unchanged_before_confirmation(self):
        old_hash = self.user.password
        response = self.request_change(email=self.other.email, user_id=self.other.pk, new_password1=self.new_password)
        self.assertRedirects(response, reverse("user:profile"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        confirmation_prefix = reverse(
            "user:profile_password_confirm", kwargs={"uidb64": "example", "token": "example"},
        ).split("example")[0]
        self.assertTrue(self.email_path().startswith(confirmation_prefix))
        self.assertNotIn(self.old_password, mail.outbox[0].body)
        self.assertNotIn(self.new_password, mail.outbox[0].body)
        self.user.refresh_from_db()
        self.assertEqual(self.user.password, old_hash)

    def test_wrong_password_sends_nothing_and_is_not_echoed(self):
        response = self.request_change(old_password="WrongPassword674!")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Поточний пароль введено неправильно", status_code=400)
        self.assertNotContains(response, "WrongPassword674!", status_code=400)
        self.assertEqual(len(mail.outbox), 0)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    def test_valid_link_get_does_not_change_password_post_changes_it_once(self):
        self.request_change()
        link = self.email_path()
        client, url = self.ready_confirmation()
        self.assertNotEqual(url, link)  # Raw token removed from URL before rendering.
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))
        response = client.post(url, {"new_password1": self.new_password, "new_password2": self.new_password})
        self.assertRedirects(response, reverse("user:profile_password_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))
        self.assertFalse(self.user.check_password(self.old_password))
        self.assertFalse(Client().get(link).context["validlink"])
        self.assertFalse(client.post(url, {"new_password1": "AnotherValidPassword67!", "new_password2": "AnotherValidPassword67!"}).context["validlink"])
        self.other.refresh_from_db()
        self.assertTrue(self.other.check_password("OtherPassword852!"))

    def test_invalid_passwords_and_mismatch_leave_old_password_active(self):
        self.request_change()
        client, url = self.ready_confirmation()
        for p1, p2 in [("123", "123"), (self.new_password, "DifferentPassword165!")]:
            response = client.post(url, {"new_password1": p1, "new_password2": p2})
            self.assertTrue(response.context["form"].errors)
            self.user.refresh_from_db()
            self.assertTrue(self.user.check_password(self.old_password))

    def test_expired_tampered_other_user_and_disabled_tokens_fail(self):
        self.request_change()
        path = self.email_path()
        future = datetime.now() + timedelta(seconds=86401)
        with patch.object(profile_password_tokens, "_now", return_value=future):
            self.assertFalse(Client().get(path).context["validlink"])
        replacement = "0" if path[-2] != "0" else "1"
        self.assertFalse(Client().get(path[:-2] + replacement + "/").context["validlink"])
        wrong_user_path = path.replace("/" + urlsafe_base64_encode(force_bytes(self.user.pk)) + "/", "/" + urlsafe_base64_encode(force_bytes(self.other.pk)) + "/")
        self.assertFalse(Client().get(wrong_user_path).context["validlink"])
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertFalse(Client().get(path).context["validlink"])

    def test_changing_email_or_password_invalidates_existing_link(self):
        self.request_change()
        path = self.email_path()
        self.user.email = "changed@example.com"
        self.user.save(update_fields=["email"])
        self.assertFalse(Client().get(path).context["validlink"])
        token = profile_password_tokens.make_token(self.user)
        self.user.set_password(self.new_password)
        self.user.save(update_fields=["password"])
        self.assertFalse(profile_password_tokens.check_token(self.user, token))

    def test_profile_token_is_scoped_separately_from_password_recovery(self):
        token = profile_password_tokens.make_token(self.user)
        self.assertFalse(default_token_generator.check_token(self.user, token))
        recovery = default_token_generator.make_token(self.user)
        self.assertFalse(profile_password_tokens.check_token(self.user, recovery))

    def test_mail_failure_and_invalid_address_do_not_change_password(self):
        with patch("users.password_change.send_mail", side_effect=SMTPException("fixture transport failure")):
            response = self.request_change()
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "Не вдалося надіслати лист", status_code=503)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))
        self.user.email = "not-an-email"
        self.user.save(update_fields=["email"])
        with patch("users.views.send_profile_password_email") as send:
            self.assertEqual(self.request_change().status_code, 400)
            send.assert_not_called()

    def test_mail_resend_and_incorrect_password_attempts_are_throttled(self):
        self.assertEqual(self.request_change().status_code, 302)
        self.assertEqual(self.request_change().status_code, 429)
        self.assertEqual(len(mail.outbox), 1)
        for _ in range(3):
            self.assertEqual(self.request_change(old_password="wrong").status_code, 400)
        self.assertEqual(self.request_change().status_code, 429)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    def test_login_post_and_csrf_are_required(self):
        self.assertEqual(self.client.get(self.request_url).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(self.request_url, {"old_password": self.old_password}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("user:profile")).status_code, 302)
        self.assertEqual(self.client.post(self.request_url, {"old_password": self.old_password}).status_code, 302)

    def test_confirm_post_requires_csrf(self):
        self.request_change()
        strict, url = self.ready_confirmation(Client(enforce_csrf_checks=True))
        self.assertEqual(strict.post(url, {"new_password1": self.new_password, "new_password2": self.new_password}).status_code, 403)

    def test_old_login_session_is_invalid_after_password_change(self):
        self.request_change()
        client, url = self.ready_confirmation()
        client.post(url, {"new_password1": self.new_password, "new_password2": self.new_password})
        self.assertEqual(self.client.get(reverse("user:profile")).status_code, 302)

    def test_password_change_between_token_check_and_save_is_rejected(self):
        self.request_change()
        client, url = self.ready_confirmation()
        original = ProfilePasswordConfirmView.form_valid

        def intervening_change(view, form):
            # Model the other request committing after dispatch checked the
            # token, but before our form_valid acquires the user row lock.
            current = get_user_model().objects.get(pk=view.user.pk)
            current.set_password("ConcurrentPassword729!")
            current.save(update_fields=["password"])
            return original(view, form)

        with patch.object(ProfilePasswordConfirmView, "form_valid", intervening_change):
            response = client.post(url, {"new_password1": self.new_password, "new_password2": self.new_password})
        self.assertFalse(response.context["validlink"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("ConcurrentPassword729!"))
        self.assertFalse(self.user.check_password(self.new_password))

    def test_no_usable_password_does_not_offer_change_form(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.client.force_login(self.user)
        response = self.client.get(reverse("user:profile"))
        self.assertNotContains(response, 'name="old_password"')
        self.assertEqual(self.request_change().status_code, 400)

    def test_invalid_canonical_origin_sends_nothing(self):
        with self.settings(REGISTRATION_PUBLIC_URL="http://untrusted.example"):
            with self.assertRaises(ValueError):
                send_profile_password_email(self.user)
        self.assertEqual(len(mail.outbox), 0)
