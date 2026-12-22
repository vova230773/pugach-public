import sqlite3
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from configurator.models import DocumentFieldMetadata, DocumentInstance, DocumentMetadata, MetadataJournal
from configurator.services.enumerations import enumeration_service
from enterprise.forms import EnterpriseDatabaseCreateForm, InformationBaseForm
from enterprise.models import EnterpriseDatabase, InformationBase
from enterprise.services.document_registry import document_registry
from enterprise.services.journal_runtime import JournalRuntimeService, journals_menu


SESSION_INFOBASE_ID = "enterprise_information_base_id"
SESSION_INFOBASE_ALIAS = "enterprise_information_base_alias"


def accounting_start_url():
    return getattr(settings, "ENTERPRISE_ACCOUNTING_START_URL", reverse("enterprise:accounting_workspace"))


def configurator_start_url():
    return reverse("configurator:index")


def save_selected_infobase(request, infobase):
    request.session[SESSION_INFOBASE_ID] = infobase.pk
    request.session[SESSION_INFOBASE_ALIAS] = infobase.database_alias
    request.session.modified = True


def launch_selected_infobase(request, infobase, target_url):
    save_selected_infobase(request, infobase)
    if request.user.is_authenticated:
        return redirect(target_url)
    return redirect_to_login(target_url, login_url=settings.LOGIN_URL)


def enterprise_databases_dir():
    base_dir = Path(
        getattr(settings, "ENTERPRISE_DATABASES_DIR", Path(settings.BASE_DIR) / "enterprise_databases")
    )
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir


def create_sqlite_database_file(alias):
    database_path = enterprise_databases_dir() / f"{alias}.sqlite3"
    if database_path.exists():
        raise ValueError("Файл бази даних з таким alias вже існує.")
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA user_version = 1")
    return database_path


def infobase_select(request):
    bases = list(InformationBase.objects.filter(is_active=True))
    selected_id = request.POST.get("selected_base") or request.GET.get("selected") or request.session.get(SESSION_INFOBASE_ID)
    selected_base = next((base for base in bases if str(base.pk) == str(selected_id)), None)
    if selected_base is None and bases:
        selected_base = bases[0]

    if request.method == "POST":
        action = request.POST.get("action")
        if action in {"enterprise", "enter"}:
            if selected_base is None:
                messages.error(request, "Спочатку додайте або виберіть інформаційну базу.")
                return redirect("enterprise:infobase_select")
            return launch_selected_infobase(request, selected_base, accounting_start_url())
        if action == "configurator":
            if selected_base is None:
                messages.error(request, "Спочатку додайте або виберіть інформаційну базу.")
                return redirect("enterprise:infobase_select")
            return launch_selected_infobase(request, selected_base, configurator_start_url())
        if action == "change":
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), login_url=settings.LOGIN_URL)
            if selected_base is None:
                messages.error(request, "Виберіть інформаційну базу для зміни.")
                return redirect("enterprise:infobase_select")
            return redirect("enterprise:infobase_edit", pk=selected_base.pk)
        if action == "delete":
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), login_url=settings.LOGIN_URL)
            if selected_base is None:
                messages.error(request, "Виберіть інформаційну базу для видалення.")
                return redirect("enterprise:infobase_select")
            deleted_name = selected_base.display_name
            selected_base.delete()
            if request.session.get(SESSION_INFOBASE_ID) == selected_base.pk:
                request.session.pop(SESSION_INFOBASE_ID, None)
                request.session.pop(SESSION_INFOBASE_ALIAS, None)
            messages.success(request, f"Запис \"{deleted_name}\" видалено зі списку.")
            return redirect("enterprise:infobase_select")
        return redirect("enterprise:infobase_select")

    return render(
        request,
        "enterprise/infobase_select.html",
        {
            "title": "Вибір інформаційної бази",
            "bases": bases,
            "selected_base": selected_base,
        },
    )


@login_required
def database_create(request):
    if request.method == "POST":
        form = EnterpriseDatabaseCreateForm(request.POST)
        if form.is_valid():
            alias = form.cleaned_data["alias"]
            try:
                database_path = create_sqlite_database_file(alias)
            except ValueError as error:
                form.add_error("alias", str(error))
            else:
                EnterpriseDatabase.objects.create(
                    alias=alias,
                    display_name=form.cleaned_data["display_name"],
                    name=str(database_path),
                )
                messages.success(request, "Окрему базу даних створено. Тепер її можна вибрати при додаванні інформаційної бази.")
                return redirect("enterprise:infobase_add")
    else:
        form = EnterpriseDatabaseCreateForm()
    return render(
        request,
        "enterprise/database_form.html",
        {"title": "Створити базу даних", "form": form},
    )


@login_required
def infobase_add(request):
    if request.method == "POST":
        form = InformationBaseForm(request.POST)
        if form.is_valid():
            infobase = form.save()
            messages.success(request, "Інформаційну базу додано до списку.")
            return redirect(f"{reverse('enterprise:infobase_select')}?selected={infobase.pk}")
    else:
        form = InformationBaseForm()
    return render(
        request,
        "enterprise/infobase_form.html",
        {"title": "Додати інформаційну базу", "form": form},
    )


@login_required
def infobase_edit(request, pk):
    infobase = get_object_or_404(InformationBase, pk=pk)
    if request.method == "POST":
        form = InformationBaseForm(request.POST, instance=infobase)
        if form.is_valid():
            infobase = form.save()
            messages.success(request, "Інформаційну базу змінено.")
            return redirect(f"{reverse('enterprise:infobase_select')}?selected={infobase.pk}")
    else:
        form = InformationBaseForm(instance=infobase)
    return render(
        request,
        "enterprise/infobase_form.html",
        {"title": "Змінити інформаційну базу", "form": form, "infobase": infobase},
    )


@login_required
def accounting_entry(request):
    selected_id = request.session.get(SESSION_INFOBASE_ID)
    selected_base = InformationBase.objects.filter(pk=selected_id, is_active=True).first()
    if selected_base is None:
        return redirect("enterprise:infobase_select")
    return redirect(accounting_start_url())


@login_required
def accounting_workspace(request):
    selected_id = request.session.get(SESSION_INFOBASE_ID)
    selected_base = InformationBase.objects.filter(pk=selected_id, is_active=True).first()
    if selected_base is None:
        return redirect("enterprise:infobase_select")
    return render(
        request,
        "enterprise/accounting_workspace.html",
        {"title": "Бухгалтерія", "selected_base": selected_base, "journals": journals_menu()},
    )


@login_required
def journals_index(request):
    selected_id = request.session.get(SESSION_INFOBASE_ID)
    selected_base = InformationBase.objects.filter(pk=selected_id, is_active=True).first()
    if selected_base is None:
        return redirect("enterprise:infobase_select")
    return render(
        request,
        "enterprise/journals_index.html",
        {"title": "Журнали", "selected_base": selected_base, "journals": journals_menu()},
    )


@login_required
def journal_runtime(request, journal_identifier):
    selected_id = request.session.get(SESSION_INFOBASE_ID)
    selected_base = InformationBase.objects.filter(pk=selected_id, is_active=True).first()
    if selected_base is None:
        return redirect("enterprise:infobase_select")
    journal = get_object_or_404(MetadataJournal, identifier=journal_identifier)
    service = JournalRuntimeService(journal.identifier, request.user, request.GET)
    context = service.context()
    context.update({"title": str(journal), "selected_base": selected_base, "journals": journals_menu()})
    return render(request, "enterprise/journal_runtime.html", context)


@login_required
def document_instance_detail(request, metadata_identifier, pk):
    metadata = get_object_or_404(DocumentMetadata, identifier=metadata_identifier)
    instance = get_object_or_404(DocumentInstance, pk=pk, metadata=metadata)
    if not document_registry.user_can_view(request.user, metadata):
        return redirect("enterprise:journals_index")
    header_fields = metadata.fields.filter(section=DocumentFieldMetadata.SECTION_HEADER).order_by("position", "id")
    if request.method == "POST":
        values = dict(instance.header_values or {})
        for field in header_fields:
            values[field.identifier] = request.POST.get(field.identifier, "")
        instance.header_values = values
        instance.save(update_fields=["header_values", "updated_at"])
        messages.success(request, "Документ записано.")
        return redirect("enterprise:document_instance_detail", metadata_identifier=metadata.identifier, pk=instance.pk)
    form_fields = []
    for field in header_fields:
        choices = []
        if field.data_type == DocumentFieldMetadata.TYPE_ENUM and field.related_enumeration_id:
            choices = enumeration_service.get_choices(field.related_enumeration.identifier)
        form_fields.append(
            {
                "field": field,
                "value": instance.header_values.get(field.identifier, ""),
                "choices": choices,
            }
        )
    return render(
        request,
        "enterprise/document_instance_detail.html",
        {
            "title": str(instance),
            "metadata": metadata,
            "instance": instance,
            "journals": journals_menu(),
            "form_fields": form_fields,
        },
    )


@login_required
def document_instance_create(request, metadata_identifier):
    metadata = get_object_or_404(DocumentMetadata, identifier=metadata_identifier)
    if not document_registry.user_can_create(request.user, metadata):
        return redirect("enterprise:journals_index")
    instance = DocumentInstance.objects.create(metadata=metadata, date=timezone.now())
    return redirect("enterprise:document_instance_detail", metadata_identifier=metadata.identifier, pk=instance.pk)
