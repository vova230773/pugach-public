"""Journal scope, routing and independent copies shared by all news sources."""
from functools import wraps
from pathlib import PurePosixPath
from uuid import uuid4

from django.core.files.storage import default_storage
from django.db import transaction
from django.shortcuts import render
from news.models import UserNews


def journal_kind(request):
    return getattr(request, "news_journal_kind", UserNews.MAIN)


def articles_for(request):
    return UserNews.objects.filter(journal_kind=journal_kind(request))


def route_for(request, name):
    prefix = "presentation_" if journal_kind(request) == UserNews.PRESENTATIONS else ""
    return "news:" + prefix + name


def scoped(view, kind):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        request.news_journal_kind = kind
        return view(request, *args, **kwargs)
    return wrapped


def render_journal(request, template, context=None, **kwargs):
    context = dict(context or {})
    names = ("journal", "article_create", "article_edit", "article_edit_lease", "bulk_action",
             "move_article", "rate_article", "delete_article", "note_create", "process_source",
             "source_image", "field_text_action", "final_news_variant", "syntax_control", "compare_visible_news")
    context.update(is_presentation=journal_kind(request) == UserNews.PRESENTATIONS,
                   journal_routes={name: route_for(request, name) for name in names})
    return render(request, template, context, **kwargs)


def clone_file(field):
    if not field or not field.name:
        return ""
    target = "news_presentation_files/" + uuid4().hex + PurePosixPath(field.name).suffix
    with field.storage.open(field.name, "rb") as source:
        return default_storage.save(target, source)


def copy_to_presentations(source, user):
    """Copy a journal/RSS/Telegram record; keep its original and physical files intact."""
    from news.models import TelegramNewsItem
    from django.core.exceptions import ValidationError
    from django.core.validators import URLValidator
    from django.db.models import Max
    from django.db import IntegrityError
    url = source.original_url if isinstance(source, UserNews) else source.link
    URLValidator()(url)
    if len(url) > 1000:
        raise ValidationError("Посилання довше за 1000 символів.")
    if UserNews.objects.filter(journal_kind=UserNews.PRESENTATIONS, original_url=url).exists():
        return None
    created_files = []
    try:
        with transaction.atomic():
            last_order = UserNews.objects.filter(journal_kind=UserNews.PRESENTATIONS).aggregate(value=Max("sort_order"))["value"]
            article = UserNews(journal_kind=UserNews.PRESENTATIONS, original_url=url,
                sort_order=(last_order + 1 if last_order is not None else 0),
                title=getattr(source, "title", "")[:250],
                paragraph_summary=(source.paragraph_summary if isinstance(source, UserNews)
                                   else source.text if isinstance(source, TelegramNewsItem)
                                   else getattr(source, "description", "")),
                event_time=getattr(source, "event_time", ""),
                rating=getattr(source, "rating", None), created_by=user, updated_by=user,
                country="", sentence_summary="")
            for target, field in (("source_photo", getattr(source, "source_photo", None)
                                   or getattr(source, "photo", None)),
                                  ("attachment", getattr(source, "attachment", None))):
                if field:
                    copied = clone_file(field)
                    created_files.append(copied)
                    setattr(article, target, copied)
            article.save()
            if isinstance(source, UserNews):
                from news.models import NewsNote
                NewsNote.objects.bulk_create([NewsNote(article=article, text=n.text, author=n.author)
                                              for n in source.notes.all()])
            return article
    except Exception as error:
        for name in created_files:
            default_storage.delete(name)
        if isinstance(error, IntegrityError) and UserNews.objects.filter(
                journal_kind=UserNews.PRESENTATIONS, original_url=url).exists():
            return None
        raise
