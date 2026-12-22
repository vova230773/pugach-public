"""Shared signup controls. Rate counters live in the database across workers."""
import hashlib
import logging
import time

import requests
from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from social_core.exceptions import AuthForbidden

from users.models import RegistrationRateLimit

logger = logging.getLogger(__name__)


class ActivationTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        return super()._make_hash_value(user, timestamp) + str(user.is_active)


activation_tokens = ActivationTokenGenerator()


def email_allowed(email):
    try:
        validate_email(email)
    except ValidationError:
        return False
    domain = email.rsplit("@", 1)[-1].lower()
    return not any(domain == item or domain.endswith("." + item)
                   for item in settings.REGISTRATION_BLOCKED_DOMAINS)


def client_ip(request):
    peer = request.META.get("REMOTE_ADDR", "unknown")
    # Only explicitly trusted, header-overwriting proxies may supply client IP.
    if peer in settings.REGISTRATION_TRUSTED_PROXIES:
        return request.META.get("HTTP_X_REAL_IP", peer)
    return peer


def allow_attempt(scope, identity, limit, seconds):
    key = hashlib.sha256((scope + ":" + identity).encode()).hexdigest()
    window = int(time.time()) // seconds
    with transaction.atomic():
        counter, _ = RegistrationRateLimit.objects.get_or_create(
            key=key, defaults={"window": window})
        counter = RegistrationRateLimit.objects.select_for_update().get(pk=counter.pk)
        if counter.window != window:
            counter.window, counter.count = window, 0
        if counter.count >= limit:
            logger.warning("Registration rejected: rate limit scope=%s", scope)
            return False
        counter.count += 1
        counter.save(update_fields=["window", "count"])
    return True


def verify_turnstile(request):
    if not settings.REGISTRATION_TURNSTILE_ENABLED:
        return True
    token = request.POST.get("cf-turnstile-response", "")
    if not token or len(token) > 2048 or not settings.TURNSTILE_SECRET_KEY:
        return False
    try:
        result = requests.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": settings.TURNSTILE_SECRET_KEY, "response": token,
                  "remoteip": client_ip(request)}, timeout=5).json()
        return (result.get("success") is True
                and result.get("hostname") in settings.TURNSTILE_HOSTNAMES
                and result.get("action") == "registration")
    except (requests.RequestException, ValueError, AttributeError):
        logger.warning("Registration rejected: Turnstile unavailable")
        return False


def google_registration_guard(strategy, details, backend, user=None, response=None,
                              social=None, **kwargs):
    # Existing associations remain usable without signup checks.
    if social is not None:
        if not user or not user.is_active:
            raise AuthForbidden(backend)
        return
    request = strategy.request
    email = details.get("email", "")
    verified = (response or {}).get("email_verified", (response or {}).get("verified_email"))
    if verified is not True or not email_allowed(email):
        raise AuthForbidden(backend)
    if user is not None:
        proof = request.session.pop("google_link_proof", {})
        age = time.time() - proof.get("at", 0)
        if (not user.is_active or proof.get("user") != user.pk
                or not 0 <= age <= 600
                or user.email.casefold() != email.casefold()):
            raise AuthForbidden(backend)
        return
    if not allow_attempt("signup", client_ip(request), 5, 900):
        raise AuthForbidden(backend)
    # A matching email alone must never grant access to a local account.
    from django.contrib.auth import get_user_model
    if get_user_model().objects.filter(email__iexact=email).exists():
        raise AuthForbidden(backend)
