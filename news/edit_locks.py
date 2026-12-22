from datetime import timedelta
from functools import wraps
from uuid import uuid4

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone

from news.models import UserNews
from news.journals import articles_for


LEASE_SECONDS = 120


def lock_message(article, user):
    if (article.editing_user_id and article.editing_user_id != user.pk
            and article.editing_expires_at and article.editing_expires_at > timezone.now()):
        owner = article.editing_user
        name = owner.get_full_name() or owner.username
        return f"Новину відкрив користувач {name}. Редагування заборонено."
    return ""


def acquire_card(article, user):
    if article.is_editing_locked or lock_message(article, user):
        return None
    article.editing_user = user
    article.editing_token = uuid4()
    article.editing_expires_at = timezone.now() + timedelta(seconds=LEASE_SECONDS)
    article.save(update_fields=("editing_user", "editing_token", "editing_expires_at"))
    return str(article.editing_token)


def release_card(article):
    article.editing_user = None
    article.editing_token = None
    article.editing_expires_at = None
    article.save(update_fields=("editing_user", "editing_token", "editing_expires_at"))


def guard_article_write(view):
    @wraps(view)
    def guarded(request, pk, *args, **kwargs):
        with transaction.atomic():
            article = get_object_or_404(
                articles_for(request).select_for_update(of=("self",)).select_related("editing_user"), pk=pk,
            )
            message = lock_message(article, request.user)
            if message:
                return JsonResponse({"ok": False, "error": message}, status=409)
            return view(request, pk, *args, **kwargs)
    return guarded
