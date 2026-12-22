from django.contrib.auth import get_user_model
from django.contrib.auth.forms import ReadOnlyPasswordHashField
from django.contrib.auth.models import Permission
from django.contrib import admin
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from unittest.mock import patch

from crm.middleware import SuperuserIdleTimeoutMiddleware


@override_settings(REGISTRATION_TURNSTILE_ENABLED=False,
                   REGISTRATION_PUBLIC_URL="https://example.com",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationTests(TestCase):
    def payload(self):
        return {"first_name": "Test", "last_name": "User", "username": "new-user",
                "email": "new-user@example.com", "password1": "SafeTestPassword472!",
                "password2": "SafeTestPassword472!"}

    def signup(self, **extra):
        return self.client.post(reverse("user:registration"), {**self.payload(), **extra})

    def test_registration_requires_email_and_single_use_confirmation(self):
        from django.core import mail
        from users.registration_security import activation_tokens
        response = self.signup()
        user = get_user_model().objects.get(username="new-user")
        self.assertRedirects(response, reverse("user:registration_pending"))
        self.assertFalse(user.is_active)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        link = reverse("user:activate", args=[user.pk, activation_tokens.make_token(user)])
        self.assertEqual(self.client.get(link).status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)  # Mail link scanners must not activate accounts.
        self.assertEqual(self.client.post(link).status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(self.client.post(link).status_code, 400)

    def test_invalid_email_domain_and_honeypot(self):
        for extra in ({"email": "invalid"}, {"email": "test@IMMENSEIGNITE.info"},
                      {"company_url": "https://spam.example"}):
            self.signup(**extra)
        self.assertFalse(get_user_model().objects.filter(username="new-user").exists())

    @override_settings(REGISTRATION_TURNSTILE_ENABLED=True)
    def test_direct_post_without_captcha_is_rejected(self):
        self.signup()
        self.assertFalse(get_user_model().objects.filter(username="new-user").exists())

    def test_rate_limit(self):
        from users.registration_security import allow_attempt
        self.assertTrue(allow_attempt("test", "one", 1, 900))
        self.assertFalse(allow_attempt("test", "one", 1, 900))
        self.assertTrue(allow_attempt("test", "two", 1, 900))

    def test_signup_rate_limit(self):
        for _ in range(5):
            self.signup(email="invalid")
        self.signup()
        self.assertFalse(get_user_model().objects.filter(username="new-user").exists())

    def test_resend_is_throttled(self):
        from django.core import mail
        self.signup()
        for _ in range(3):
            self.client.post(reverse("user:registration_pending"))
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(PASSWORD_RESET_TIMEOUT=0)
    def test_expired_token(self):
        from users.registration_security import activation_tokens
        self.signup()
        user = get_user_model().objects.get(username="new-user")
        token = activation_tokens.make_token(user)
        from datetime import datetime, timedelta
        with patch.object(activation_tokens, "_now", return_value=datetime.now()+timedelta(seconds=5)):
            response = self.client.post(reverse("user:activate", args=[user.pk, token]))
        self.assertEqual(response.status_code, 400)

    def test_existing_disabled_user_cannot_be_activated(self):
        from users.registration_security import activation_tokens
        user = get_user_model().objects.create_user(username="disabled", is_active=False)
        response = self.client.post(reverse("user:activate", args=[user.pk, activation_tokens.make_token(user)]))
        self.assertEqual(response.status_code, 400)

    def test_existing_user_can_login(self):
        user = get_user_model().objects.create_user(username="existing", password="SafeTestPassword472!")
        with patch("users.views.start_news_parsing_after_login"):
            self.client.post(reverse("user:login"), {"username": user.username, "password": "SafeTestPassword472!"})
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    @override_settings(REGISTRATION_TURNSTILE_ENABLED=True, TURNSTILE_SECRET_KEY="test",
                       TURNSTILE_HOSTNAMES=["example.com"])
    def test_turnstile_checks_server_response(self):
        from users.registration_security import verify_turnstile
        request = RequestFactory().post("/", {"cf-turnstile-response": "token"})
        with patch("users.registration_security.requests.post") as post:
            for data, expected in [({"success": True, "hostname": "example.com", "action": "registration"}, True),
                                   ({"success": True, "hostname": "evil.example", "action": "registration"}, False),
                                   ({"success": False}, False),
                                   ({"success": True, "hostname": "example.com", "action": "login"}, False)]:
                post.return_value.json.return_value = data
                self.assertEqual(verify_turnstile(request), expected)

    def test_google_new_account_policy(self):
        from types import SimpleNamespace
        from social_core.exceptions import AuthForbidden
        from users.registration_security import google_registration_guard
        strategy = SimpleNamespace(request=RequestFactory().get("/"))
        for details, response in [({"email": "x@blocked.test"}, {"email_verified": True}),
                                  ({"email": "x@example.com"}, {"email_verified": False})]:
            with self.assertRaises(AuthForbidden):
                google_registration_guard(strategy, details, None, response=response)
        google_registration_guard(strategy, {"email": "ok@example.com"}, None,
                                  response={"email_verified": True})


class UserAdminTests(TestCase):
    def test_user_admin_uses_django_password_change_widget(self):
        user_model = get_user_model()
        admin_user = user_model.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="SafeTestPassword472!",
        )
        edited_user = user_model.objects.create_user(
            username="edited",
            email="edited@example.com",
            password="SafeTestPassword472!",
        )
        request = RequestFactory().get(reverse("admin:users_user_change", args=[edited_user.pk]))
        request.user = admin_user
        user_admin = admin.site._registry[user_model]
        form_class = user_admin.get_form(request, edited_user)

        self.assertIsInstance(form_class.base_fields["password"], ReadOnlyPasswordHashField)

    def test_user_admin_subsystem_checkboxes_save_direct_permissions(self):
        user_model = get_user_model()
        admin_user = user_model.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="SafeTestPassword472!",
        )
        edited_user = user_model.objects.create_user(
            username="edited",
            email="edited@example.com",
            password="SafeTestPassword472!",
        )
        news_permission = Permission.objects.get(
            codename="can_use_news_journal",
            content_type__app_label="news",
        )
        cabinet_permission = Permission.objects.get(
            codename="can_use_my_cabinet",
            content_type__app_label="news",
        )

        self.client.force_login(admin_user)
        response = self.client.post(
            reverse("admin:users_user_change", args=[edited_user.pk]),
            {
                "username": edited_user.username,
                "password": edited_user.password,
                "first_name": edited_user.first_name,
                "last_name": edited_user.last_name,
                "email": edited_user.email,
                "is_active": "on",
                "date_joined_0": edited_user.date_joined.strftime("%Y-%m-%d"),
                "date_joined_1": edited_user.date_joined.strftime("%H:%M:%S"),
                "last_login_0": "",
                "last_login_1": "",
                "phone_number": "",
                "inn": "",
                "akod": "",
                "is_news_user": "on",
                "is_my_cabinet_user": "on",
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 302)
        edited_user.refresh_from_db()
        self.assertTrue(edited_user.user_permissions.filter(pk=news_permission.pk).exists())
        self.assertTrue(edited_user.user_permissions.filter(pk=cabinet_permission.pk).exists())


class SuperuserIdleTimeoutTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = SuperuserIdleTimeoutMiddleware(lambda request: None)

    def request_for_user(self, user):
        request = self.factory.get("/")
        SessionMiddleware(lambda req: None).process_request(request)
        request.session.save()
        request.user = user
        return request

    @override_settings(SUPERUSER_IDLE_TIMEOUT_SECONDS=900)
    def test_superuser_is_logged_out_after_idle_timeout(self):
        user = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="pass",
        )
        request = self.request_for_user(user)
        request.session[SuperuserIdleTimeoutMiddleware.session_key] = 1_000.0

        with patch("crm.middleware.time.time", return_value=1_901.0):
            self.middleware.process_request(request)

        self.assertFalse(request.user.is_authenticated)

    @override_settings(SUPERUSER_IDLE_TIMEOUT_SECONDS=900)
    def test_regular_user_is_not_logged_out_by_superuser_timeout(self):
        user = get_user_model().objects.create_user(
            username="regular",
            email="regular@example.com",
            password="pass",
        )
        request = self.request_for_user(user)
        request.session[SuperuserIdleTimeoutMiddleware.session_key] = 1_000.0

        with patch("crm.middleware.time.time", return_value=1_901.0):
            self.middleware.process_request(request)

        self.assertTrue(request.user.is_authenticated)


@override_settings(SOCIAL_AUTH_GOOGLE_OAUTH2_KEY="test-client",
                   SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET="test-secret")
class GoogleAuthenticationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="google-local", email="local@example.com", password="SafeTestPassword472!")

    def test_callback_without_state_redirects_with_ukrainian_message(self):
        response = self.client.get(reverse("social:complete", args=["google-oauth2"]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("user:login"))
        response = self.client.get(response.url)
        self.assertContains(response, "Не вдалося увійти через Google")

    def test_rejected_callback_redirects_instead_of_server_error(self):
        from social_core.exceptions import AuthForbidden
        from social_core.backends.google import GoogleOAuth2
        with patch.object(GoogleOAuth2, "auth_complete", side_effect=AuthForbidden(GoogleOAuth2())):
            response = self.client.get(reverse("social:complete", args=["google-oauth2"]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("user:login"))

    def test_link_requires_login_and_password(self):
        url = reverse("user:google_link")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        self.client.get(url)
        self.assertNotIn("google_link_proof", self.client.session)
        self.client.post(url, {"password": "wrong"})
        self.assertNotIn("google_link_proof", self.client.session)
        response = self.client.post(url, {"password": "SafeTestPassword472!"})
        self.assertRedirects(response, reverse("social:begin", args=["google-oauth2"]), fetch_redirect_response=False)
        self.assertEqual(self.client.session["google_link_proof"]["user"], self.user.pk)

    def guard(self, **kwargs):
        from types import SimpleNamespace
        from users.registration_security import google_registration_guard
        session = kwargs.pop("session", {})
        strategy = SimpleNamespace(request=SimpleNamespace(session=session))
        return google_registration_guard(strategy, kwargs.pop("details", {"email": self.user.email}),
                                         None, response={"email_verified": True}, **kwargs)

    def test_email_match_does_not_link_anonymous_user(self):
        from social_core.exceptions import AuthForbidden
        with patch("users.registration_security.allow_attempt", return_value=True):
            from types import SimpleNamespace
            from users.registration_security import google_registration_guard
            with self.assertRaises(AuthForbidden):
                google_registration_guard(SimpleNamespace(request=RequestFactory().get("/")),
                    {"email": self.user.email}, None, response={"email_verified": True})

    def test_link_proof_required_single_use_and_same_email(self):
        import time
        from social_core.exceptions import AuthForbidden
        with self.assertRaises(AuthForbidden):
            self.guard(user=self.user)
        session = {"google_link_proof": {"user": self.user.pk, "at": time.time()}}
        self.guard(user=self.user, session=session)
        self.assertNotIn("google_link_proof", session)
        for proof, email in [({"user": self.user.pk, "at": time.time()-601}, self.user.email),
                             ({"user": self.user.pk+1, "at": time.time()}, self.user.email),
                             ({"user": self.user.pk, "at": time.time()}, "other@example.com")]:
            with self.assertRaises(AuthForbidden):
                self.guard(user=self.user, session={"google_link_proof": proof}, details={"email": email})

    def test_previously_linked_users_do_not_need_signup_or_link_proof(self):
        self.guard(user=self.user, social=object())
        self.user.is_active = False
        from social_core.exceptions import AuthForbidden
        with self.assertRaises(AuthForbidden):
            self.guard(user=self.user, social=object())
