import time
import logging

from django.conf import settings
from django.contrib import auth, messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.contrib.auth import get_user_model
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from core.views import Main
from users.forms import ProfileForm, ProfilePasswordEmailForm, UserLoginForm, UserRegistrationForm
from users.password_change import send_profile_password_email


logger = logging.getLogger(__name__)


class CustomHtmxMixin:
    def dispatch(self, request, *args, **kwargs):
        self.template_htmx = self.template_name
        if not self.request.META.get("HTTP_HX_REQUEST"):
            self.template_name = "components/include_block.html"
        else:
            time.sleep(1)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        kwargs["template_htmx"] = self.template_htmx
        return super().get_context_data(**kwargs)


def _safe_next_url(request):
    """Повертає безпечний next-url з POST або GET, або None, якщо його немає / він небезпечний."""
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return None


def _login_redirect_with_next(request):
    """Редірект на сторінку логіну, зберігаючи next (для показу помилок валідації)."""
    next_url = _safe_next_url(request)
    login_url = reverse("user:login")
    if next_url:
        login_url = f"{login_url}?next={next_url}"
    return HttpResponseRedirect(login_url)


def start_news_parsing_after_login():
    try:
        from news.views import start_news_sources_refresh

        start_news_sources_refresh()
    except Exception:
        logger.exception("Failed to start news parsing after login")


def login(request):
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user_model = get_user_model()

        if not username:
            messages.error(request, "Авторизація не виконана: не введено ім'я користувача.")
            return _login_redirect_with_next(request)

        if not password:
            messages.error(request, "Авторизація не виконана: не введено пароль.")
            return _login_redirect_with_next(request)

        matched_user = user_model.objects.filter(username__iexact=username).first()
        if not matched_user:
            messages.error(
                request,
                "Авторизація не виконана: користувача з таким ім'ям не знайдено.",
            )
            return _login_redirect_with_next(request)

        auth_username = matched_user.username if matched_user else username
        user = auth.authenticate(request, username=auth_username, password=password)

        if user:
            auth.login(request, user)
            start_news_parsing_after_login()
            messages.success(request, f"{user.username}, ви увійшли в акаунт")

            next_url = _safe_next_url(request)
            if next_url:
                return HttpResponseRedirect(next_url)

            return HttpResponseRedirect(
                settings.LOGIN_REDIRECT_URL
            )

        if matched_user.check_password(password) and not matched_user.is_active:
            messages.error(
                request,
                "Авторизація не виконана: обліковий запис вимкнений.",
            )
        else:
            messages.error(request, "Авторизація не виконана: невірний пароль.")
        return _login_redirect_with_next(request)

    form = UserLoginForm()
    context = {"title": "Кабінет контрагента", "form": form}
    return render(request, "login.html", context)


def _send_activation(user):
    from django.core.mail import send_mail
    from django.template.loader import render_to_string
    from users.registration_security import activation_tokens
    if not settings.REGISTRATION_PUBLIC_URL:
        raise ValueError("REGISTRATION_PUBLIC_URL must be configured")
    link = settings.REGISTRATION_PUBLIC_URL + reverse(
        "user:activate", args=[user.pk, activation_tokens.make_token(user)])
    send_mail("Підтвердіть реєстрацію", render_to_string(
        "registration_email.txt", {"activation_url": link}),
        settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False)


def registration(request):
    from django.db import transaction
    from users.models import PendingRegistration
    from users.registration_security import allow_attempt, client_ip, verify_turnstile
    form = UserRegistrationForm(data=request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not allow_attempt("signup", client_ip(request), 5, 900):
            form.add_error(None, "Забагато спроб. Спробуйте через 15 хвилин.")
        elif request.POST.get("company_url") or not verify_turnstile(request):
            logger.warning("Registration rejected: bot check")
            form.add_error(None, "Не вдалося пройти перевірку. Повторіть спробу.")
        elif form.is_valid():
            with transaction.atomic():
                user = form.save(commit=False)
                user.is_active = False
                user.save()
                PendingRegistration.objects.create(user=user)
            request.session["pending_registration"] = user.pk
            allow_attempt("resend-minute", user.email.lower(), 1, 60)
            allow_attempt("resend-hour", user.email.lower(), 5, 3600)
            try:
                _send_activation(user)
            except Exception:
                logger.warning("Activation email delivery failed")
                messages.error(request, "Не вдалося надіслати лист. Спробуйте повторне надсилання пізніше.")
            return HttpResponseRedirect(reverse("user:registration_pending"))
    return render(request, "registration.html", {
        "title": "Реєстрація", "form": form,
        "turnstile_enabled": settings.REGISTRATION_TURNSTILE_ENABLED,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY})


def registration_pending(request):
    from users.models import PendingRegistration
    from users.registration_security import allow_attempt, client_ip
    if request.method == "POST":
        pending = PendingRegistration.objects.select_related("user").filter(
            user_id=request.session.get("pending_registration"), user__is_active=False).first()
        if pending and all([
            allow_attempt("resend-ip", client_ip(request), 10, 3600),
            allow_attempt("resend-minute", pending.user.email.lower(), 1, 60),
            allow_attempt("resend-hour", pending.user.email.lower(), 5, 3600),
        ]):
            try:
                _send_activation(pending.user)
            except Exception:
                logger.warning("Activation email delivery failed")
        messages.info(request, "Якщо надсилання доступне, лист буде надіслано. Перевірте пошту або спробуйте пізніше.")
        return HttpResponseRedirect(reverse("user:registration_pending"))
    return render(request, "registration_pending.html")


def activate_registration(request, uid, token):
    from django.db import transaction
    from users.models import PendingRegistration
    from users.registration_security import activation_tokens
    with transaction.atomic():
        pending = PendingRegistration.objects.select_for_update().select_related("user").filter(user_id=uid).first()
        valid = bool(pending and not pending.user.is_active
                     and activation_tokens.check_token(pending.user, token))
        if valid and request.method == "POST":
            pending.user.is_active = True
            pending.user.save(update_fields=["is_active"])
            pending.delete()
            messages.success(request, "Email підтверджено. Увійдіть у свій обліковий запис.")
            return HttpResponseRedirect(reverse("user:login"))
    return render(request, "registration_activate.html", {"valid": valid}, status=200 if valid else 400)


@login_required
def profile(request):
    if request.method == "POST":
        form = ProfileForm(data=request.POST, instance=request.user, files=request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, "Кабінет оновився")
            return HttpResponseRedirect(reverse("user:profile"))

        messages.error(request, "Щось не так")
        return render(request, "profile.html", {
            "title": "Кабінет", "form": form,
            "password_change_form": ProfilePasswordEmailForm(request.user),
        }, status=400)

    form = ProfileForm(instance=request.user)
    context = {"title": "Кабінет", "form": form, "password_change_form": ProfilePasswordEmailForm(request.user)}
    return render(request, "profile.html", context)


@login_required
@require_http_methods(["POST"])
@sensitive_post_parameters("old_password")
@never_cache
def profile_password_request(request):
    from users.registration_security import allow_attempt

    user = request.user
    form = ProfilePasswordEmailForm(user)
    status = 400
    error = ""
    if not allow_attempt("profile-password-attempt", str(user.pk), 5, 900):
        error = "Забагато запитів зміни пароля. Спробуйте через 15 хвилин."
        status = 429
    else:
        form = ProfilePasswordEmailForm(user, request.POST)
        if form.is_valid():
            if not allow_attempt("profile-password-email", str(user.pk), 1, 60):
                form.add_error(None, "Повторний запит на лист можливий через хвилину.")
                status = 429
            else:
                try:
                    send_profile_password_email(user)
                except Exception:
                    # Do not log tokens, credentials or mail transport responses.
                    logger.warning("Profile password email failed for user_id=%s", user.pk)
                    form.add_error(None, "Не вдалося надіслати лист. Пароль не змінено. Спробуйте пізніше.")
                    status = 503
                else:
                    messages.success(request, "Лист із посиланням для зміни пароля надіслано на email вашого профілю. Перевірте також папку «Спам».")
                    return HttpResponseRedirect(reverse("user:profile"))
    return render(request, "profile.html", {
        "title": "Кабінет", "form": ProfileForm(instance=user),
        "password_change_form": form, "password_change_error": error,
    }, status=status)


def logout(request):
    auth.logout(request)
    messages.success(request, "Ви вийшли з облікового запису!")
    return HttpResponseRedirect(reverse("core:cabinet"))


def sepvices(request):
    context = {"title": "Оформлення замовлення на послугу"}
    return render(request, "services.html", context=context)


def sepvices2(request):
    context = {"title": "Оформлення замовлення на послугу"}
    return render(request, "services2.html", context=context)




@login_required(login_url="user:login")
@require_http_methods(["GET", "POST"])
def link_google(request):
    from users.registration_security import allow_attempt, client_ip
    if request.method == "POST":
        permitted = allow_attempt("google-link", str(request.user.pk) + ":" + client_ip(request), 5, 900)
        if permitted and request.user.check_password(request.POST.get("password", "")):
            request.session["google_link_proof"] = {"user": request.user.pk, "at": time.time()}
            return HttpResponseRedirect(reverse("social:begin", args=["google-oauth2"]))
        messages.error(request, "Не вдалося підтвердити пароль або перевищено ліміт спроб.")
    return render(request, "google_link.html")
