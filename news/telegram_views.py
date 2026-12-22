import logging
import threading

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from news.decorators import news_user_required
from news.telegram_cleanup import copy_journal_photo
from news.models import TelegramChannel, TelegramNewsItem, UserNews
from news.rss import PERIOD_CHOICES, PERIOD_DELTAS, RSS_PAGE_SIZE
from news.telegram import normalize_channel_url, run_telegram_refresh, scan_status, recover_stale_scan, session_lock, TelegramSetupError


@news_user_required
@require_GET
def telegram_journal(request):
    recover_stale_scan()
    channels = TelegramChannel.objects.annotate(
        item_count=Count("news_items", filter=Q(news_items__text__regex=r"\S"))
    )
    items = TelegramNewsItem.objects.select_related("channel").filter(
        channel__is_active=True, text__regex=r"\S"
    )
    selected_channel = request.GET.get("channel", "")
    if selected_channel:
        if not selected_channel.isdecimal():
            selected_channel = ""
        else:
            items = items.filter(channel_id=selected_channel)
    period = request.GET.get("period", "all")
    if period not in dict(PERIOD_CHOICES):
        period = "all"
    if period in PERIOD_DELTAS:
        items = items.filter(published_at__gte=timezone.now() - PERIOD_DELTAS[period])
    keywords = request.GET.get("keywords", "").strip()
    if keywords:
        query = Q()
        for keyword in keywords.split(","):
            if keyword.strip():
                query |= Q(search_text__contains=keyword.strip().casefold())
        items = items.filter(query | Q(is_selected=True))
    items = items.order_by("-is_selected", "-published_at", "-id")
    page = Paginator(items, RSS_PAGE_SIZE).get_page(request.GET.get("page"))
    for item in page:
        # Compact only the displayed whitespace; keep source text intact for transfers.
        item.display_text = "\n".join(line.strip() for line in item.text.splitlines() if line.strip())
    query = request.GET.copy()
    query.pop("page", None)
    channel_query = query.copy()
    channel_query.pop("channel", None)
    return render(request, "news/telegram_journal.html", {
        "title": "Telegram-новини", "channels": channels, "selected_channel": selected_channel,
        "page_obj": page, "found_count": page.paginator.count, "page_query": query.urlencode(),
        "channel_query": channel_query.urlencode(), "period_choices": PERIOD_CHOICES,
        "period": period, "keywords": keywords, "scan_status": scan_status(),
    })


@news_user_required
@require_POST
def telegram_channel_save(request, pk=None):
    channel = get_object_or_404(TelegramChannel, pk=pk) if pk else TelegramChannel()
    try:
        url = normalize_channel_url(request.POST.get("channel_url"))
        if pk and channel.channel_url != url:
            # Editing an address changes the source; keep historical items tied to their original source.
            raise ValueError("Щоб змінити адресу, додайте новий канал. Тут можна змінити назву.")
        channel.channel_url = url
        channel.name = str(request.POST.get("name") or url.removeprefix("https://t.me/")).strip()
        channel.full_clean()
        channel.save()
    except (ValueError, ValidationError, IntegrityError) as exc:
        messages.error(request, "Канал уже доданий або дані некоректні." if isinstance(exc, IntegrityError) else str(exc))
    else:
        messages.success(request, "Канал збережено.")
    return redirect("news:telegram_journal")


@news_user_required
@require_POST
def telegram_channel_toggle(request, pk):
    channel = get_object_or_404(TelegramChannel, pk=pk)
    channel.is_active = not channel.is_active
    channel.save(update_fields=("is_active",))
    return redirect("news:telegram_journal")


@news_user_required
@require_POST
def telegram_channel_delete(request, pk):
    get_object_or_404(TelegramChannel, pk=pk).delete()
    # Photos are retained because already-transferred journal entries may refer to them.
    messages.success(request, "Канал видалено. Перенесені до журналу новини збережено.")
    return redirect("news:telegram_journal")


@news_user_required
@require_POST
def telegram_refresh_start(request):
    try:
        with session_lock():
            pass
    except TelegramSetupError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=409)
    thread = threading.Thread(target=run_telegram_refresh, daemon=True, name="telegram-news-refresh")
    thread.start()
    return JsonResponse({"ok": True})


@news_user_required
@require_GET
def telegram_refresh_status(request):
    recover_stale_scan()
    return JsonResponse({"ok": True, "status": scan_status()})


@news_user_required
@require_POST
def telegram_item_select(request, pk):
    item = get_object_or_404(TelegramNewsItem, pk=pk, channel__is_active=True)
    item.is_selected = request.POST.get("is_selected") == "1"
    item.save(update_fields=("is_selected",))
    return JsonResponse({"ok": True})


@news_user_required
@require_POST
def telegram_transfer_selected(request):
    ids = request.POST.getlist("item_ids")
    created, existed = 0, 0
    with transaction.atomic():
        items = TelegramNewsItem.objects.select_for_update().filter(pk__in=ids, channel__is_active=True)
        for item in items:
            if UserNews.objects.filter(journal_kind=UserNews.MAIN, original_url=item.link).exists():
                existed += 1
                continue
            UserNews.objects.create(original_url=item.link, title=item.title[:250], paragraph_summary=item.text,
                                    sentence_summary="", source_photo=copy_journal_photo(item.photo.name),
                                    created_by=request.user, updated_by=request.user)
            item.is_selected = False
            item.save(update_fields=("is_selected",))
            created += 1
    messages.info(request, f"Перенесено: {created}. Уже в журналі: {existed}.")
    return redirect("news:telegram_journal")


@news_user_required
@require_POST
def telegram_transfer_to_presentations(request):
    from news.journals import copy_to_presentations
    ids = request.POST.getlist("item_ids")
    created = existed = errors = 0
    for item in TelegramNewsItem.objects.filter(pk__in=ids, channel__is_active=True).order_by("pk"):
        try:
            article = copy_to_presentations(item, request.user)
            if article is None:
                existed += 1
            else:
                created += 1
                item.is_selected = False
                item.save(update_fields=["is_selected"])
        except Exception:
            errors += 1
            logging.getLogger(__name__).exception("Could not copy Telegram item %s to presentations", item.pk)
    messages.info(request, f"До презентацій: {created}. Уже існували: {existed}. Помилки: {errors}.")
    return redirect("news:telegram_journal")
