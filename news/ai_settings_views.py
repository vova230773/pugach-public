from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from news.ai_settings_forms import AIPromptForm
from news.metadata.ai_prompt import AIPromptModule, PromptConflict
from news.models import AIPrompt


def superuser_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), login_url=reverse("user:login"))
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def prompt_payload(prompt):
    return {"version": prompt.version, "system_prompt": prompt.system_prompt,
        "user_template": prompt.user_template, "model_name": prompt.model_name,
        "updated_at": timezone.localtime(prompt.updated_at).strftime("%d.%m.%Y %H:%M:%S"),
        "updated_by": prompt.updated_by.get_username() if prompt.updated_by else "Початкове налаштування"}


@superuser_required
@require_GET
def settings_page(request):
    prompts = AIPrompt.objects.select_related("updated_by").all()
    operations = [{"prompt": prompt, "form": AIPromptForm(prompt=prompt)} for prompt in prompts]
    return render(request, "news/ai_settings.html", {"operations": operations})


@superuser_required
@require_POST
def save_prompt(request, key):
    prompt = get_object_or_404(AIPrompt, operation_key=key)
    form = AIPromptForm(request.POST, prompt=prompt)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": form.errors.get_json_data()}, status=400)
    try:
        values = {name: form.cleaned_data[name] for name in ("system_prompt", "user_template", "model_name")}
        prompt = AIPromptModule(prompt, request.user).save(form.cleaned_data["version"], values)
    except PromptConflict as error:
        return JsonResponse({"ok": False, "error": str(error)}, status=409)
    except ValidationError as error:
        return JsonResponse({"ok": False, "error": " ".join(error.messages)}, status=400)
    return JsonResponse({"ok": True, "prompt": prompt_payload(prompt)})


@superuser_required
@require_POST
def reset_prompt(request, key):
    prompt = get_object_or_404(AIPrompt, operation_key=key)
    try:
        version = int(request.POST.get("version", ""))
        prompt = AIPromptModule(prompt, request.user).save(version, reset=True)
    except (ValueError, ValidationError):
        return JsonResponse({"ok": False, "error": "Некоректні дані запиту."}, status=400)
    except PromptConflict as error:
        return JsonResponse({"ok": False, "error": str(error)}, status=409)
    return JsonResponse({"ok": True, "prompt": prompt_payload(prompt)})


@superuser_required
@require_GET
def prompt_history(request, key):
    prompt = get_object_or_404(AIPrompt, operation_key=key)
    page = Paginator(prompt.revisions.select_related("created_by"), 10).get_page(request.GET.get("page"))
    return JsonResponse({"ok": True, "name": prompt.name, "next_page": page.next_page_number() if page.has_next() else None,
        "revisions": [{"version": r.version, "system_prompt": r.system_prompt, "user_template": r.user_template,
            "model_name": r.model_name, "action": r.get_action_display(),
            "created_at": timezone.localtime(r.created_at).strftime("%d.%m.%Y %H:%M:%S"),
            "created_by": r.created_by.get_username() if r.created_by else "Початкове налаштування"} for r in page]})
