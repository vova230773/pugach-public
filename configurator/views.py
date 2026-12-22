import json
import uuid

from django.apps import apps
from django.forms import ValidationError
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Permission
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from configurator.forms import ConstantForm, DirectoryAttributeForm, DirectoryForm
from configurator.metadata.directories import DirectoryMetadataModule
from configurator.metadata.documents import DocumentMetadataModule
from configurator.metadata.enumerations import MetadataEnumerationModule
from configurator.models import (
    Constant,
    Directory,
    DirectoryAttribute,
    DirectoryElementFormItem,
    DirectoryElementFormMetadata,
    DocumentFieldMetadata,
    DocumentFormItem,
    DocumentFormMetadata,
    DocumentMetadata,
    MetadataEnumeration,
    MetadataEnumerationValue,
    MetadataJournal,
    MetadataJournalColumn,
    MetadataJournalDocument,
)
from enterprise.models import InformationBase
from enterprise.views import SESSION_INFOBASE_ID


CONFIGURATION_BRANCHES = (
    ("constants", "Константи"),
    ("directories", "Довідники"),
    ("documents", "Документи"),
    ("journals", "Журнали"),
    ("enumerations", "Перечислення"),
    ("reports", "Звіти"),
    ("processings", "Обробки"),
    ("chart_of_accounts", "План рахунків"),
    ("registers", "Регістри"),
    ("users", "Користувачі"),
    ("rights", "Права"),
    ("settings", "Налаштування"),
)

SYSTEM_SETTINGS_APPS = {
    "admin",
    "authtoken",
    "contenttypes",
    "enterprise",
    "sessions",
    "social_django",
}


def _constant_payload(constant):
    return {
        "id": constant.pk,
        "identifier": constant.identifier,
        "synonym": constant.synonym,
        "comment": constant.comment,
        "value_type": constant.value_type,
        "value_type_title": constant.get_value_type_display(),
        "length": constant.length,
        "precision": constant.precision,
        "unlimited": constant.unlimited,
        "related_directory": constant.related_directory_id or "",
        "related_directory_title": str(constant.related_directory) if constant.related_directory_id else "",
        "related_document": constant.related_document_id or "",
        "related_document_title": str(constant.related_document) if constant.related_document_id else "",
        "related_enumeration": constant.related_enumeration_id or "",
        "related_enumeration_title": str(constant.related_enumeration) if constant.related_enumeration_id else "",
        "tree_title": constant.synonym or constant.identifier,
        "node_id": f"constant:{constant.pk}",
    }


def _next_constant_identifier():
    index = 1
    while Constant.objects.filter(identifier__iexact=f"НоваКонстанта{index}").exists():
        index += 1
    return f"НоваКонстанта{index}"


def _directory_payload(directory):
    element_form = getattr(directory, "element_form", None)
    return {
        "id": directory.pk,
        "identifier": directory.identifier,
        "synonym": directory.synonym,
        "comment": directory.comment,
        "parent": directory.parent_id or "",
        "parent_title": str(directory.parent) if directory.parent_id else "",
        "levels": directory.levels,
        "code_length": directory.code_length,
        "name_length": directory.name_length,
        "code_series": directory.code_series,
        "code_type": directory.code_type,
        "main_presentation": directory.main_presentation,
        "groups_on_top": directory.groups_on_top,
        "auto_numbering": directory.auto_numbering,
        "unique_control": directory.unique_control,
        "shared_item_group_form": directory.shared_item_group_form,
        "attributes": [_attribute_payload(attribute) for attribute in directory.requisites.all()],
        "element_form": _directory_element_form_payload(element_form) if element_form else None,
        "forms_metadata": directory.forms_metadata,
        "tree_title": directory.synonym or directory.identifier,
        "node_id": f"directory:{directory.pk}",
    }


def _directory_element_form_payload(element_form):
    return {
        "id": element_form.pk,
        "directory": element_form.directory_id,
        "title": element_form.title,
        "columns": element_form.columns,
        "items": [_directory_element_form_item_payload(item) for item in element_form.items.select_related("attribute").all()],
        "available_fields": _directory_element_form_available_fields(element_form.directory, element_form),
        "field_kind_choices": _choices_payload(DirectoryElementFormItem.FIELD_KIND_CHOICES),
        "system_field_choices": _choices_payload(DirectoryElementFormItem.SYSTEM_FIELD_CHOICES),
        "control_type_choices": _choices_payload(DirectoryElementFormItem.CONTROL_CHOICES),
        "width_choices": _choices_payload(DirectoryElementFormItem.WIDTH_CHOICES),
    }


def _directory_element_form_item_payload(item):
    return {
        "id": item.pk,
        "field_kind": item.field_kind,
        "field_kind_title": item.get_field_kind_display(),
        "system_field": item.system_field,
        "system_field_title": item.get_system_field_display() if item.system_field else "",
        "attribute": item.attribute_id or "",
        "attribute_identifier": item.attribute.identifier if item.attribute_id else "",
        "field_title": item.field_title,
        "label": item.label,
        "control_type": item.control_type,
        "control_type_title": item.get_control_type_display(),
        "required": item.required,
        "visible": item.visible,
        "read_only": item.read_only,
        "width": item.width,
        "width_title": item.get_width_display(),
        "position": item.position,
        "position_y": item.position_y,
        "title": item.label or item.field_title,
    }


def _directory_element_form_available_fields(directory, element_form):
    used_system = set(
        element_form.items.filter(field_kind=DirectoryElementFormItem.FIELD_KIND_SYSTEM).values_list("system_field", flat=True)
    )
    used_attributes = set(
        element_form.items.filter(field_kind=DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE).values_list("attribute_id", flat=True)
    )
    fields = [
        {
            "field_kind": DirectoryElementFormItem.FIELD_KIND_SYSTEM,
            "value": field,
            "title": title,
            "used": field in used_system,
        }
        for field, title in DirectoryElementFormItem.SYSTEM_FIELD_CHOICES
    ]
    fields.extend(
        {
            "field_kind": DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE,
            "value": attribute.pk,
            "title": attribute.synonym or attribute.identifier,
            "identifier": attribute.identifier,
            "value_type": attribute.value_type,
            "value_type_title": attribute.get_value_type_display(),
            "used": attribute.pk in used_attributes,
        }
        for attribute in directory.requisites.order_by("position", "id")
    )
    return fields


def _document_payload(document):
    document_form = DocumentFormMetadata.objects.filter(document=document).first()
    return {
        "id": document.pk,
        "identifier": document.identifier,
        "synonym": document.synonym,
        "comment": document.comment,
        "journal": document.journal,
        "numerator": document.numerator,
        "periodicity": document.periodicity,
        "number_type": document.number_type,
        "number_length": document.number_length,
        "auto_numbering": document.auto_numbering,
        "unique_control": document.unique_control,
        "allow_posting": document.allow_posting,
        "auto_delete_movements": document.auto_delete_movements,
        "auto_row_numbering": document.auto_row_numbering,
        "accounting": document.accounting,
        "calculation_accounting": document.calculation_accounting,
        "operational_accounting": document.operational_accounting,
        "header_fields": [_document_field_payload(field) for field in document.fields.filter(section=DocumentFieldMetadata.SECTION_HEADER)],
        "table_fields": [_document_field_payload(field) for field in document.fields.filter(section=DocumentFieldMetadata.SECTION_TABLE)],
        "document_form": _document_form_payload(document_form) if document_form else None,
        "forms_metadata": document.forms_metadata,
        "module_metadata": document.module_metadata,
        "tree_title": document.synonym or document.identifier,
        "node_id": f"document:{document.pk}",
    }


def _document_form_item_payload(item):
    field = item.field
    return {
        "id": item.pk,
        "field": field.pk if field else "",
        "field_identifier": field.identifier if field else item.source_key,
        "field_section": field.section if field else DocumentFieldMetadata.SECTION_HEADER,
        "field_title": field.synonym or field.identifier if field else item.source_key,
        "data_type": field.data_type if field else item.source_key,
        "data_type_title": field.get_data_type_display() if field else "Системне поле",
        "item_type": item.item_type,
        "source_type": item.source_type,
        "source_key": item.source_key,
        "title": item.title or (field.synonym or field.identifier if field else item.source_key),
        "visible": item.visible,
        "width": item.width,
        "position": item.position,
    }


def _document_form_payload(document_form):
    if not document_form:
        return None
    items = [
        _document_form_item_payload(item)
        for item in document_form.items.select_related("field").order_by("field__section", "position", "id")
    ]
    used_field_ids = {item["field"] for item in items}
    available_fields = []
    available_fields.extend(
        {
            "value": key,
            "id": key,
            "section": DocumentFieldMetadata.SECTION_HEADER,
            "section_title": "Шапка документа",
            "identifier": key,
            "title": title,
            "data_type": data_type,
            "data_type_title": "Системне поле",
            "source_type": "system",
            "used": any(item["source_type"] == "system" and item["source_key"] == key for item in items),
        }
        for key, title, data_type in (
            ("number", "Номер", "string"),
            ("date", "Дата", "date"),
        )
    )
    for field in document_form.document.fields.order_by("section", "position", "id"):
        available_fields.append(
            {
                "value": field.pk,
                "id": field.pk,
                "section": field.section,
                "section_title": field.get_section_display(),
                "identifier": field.identifier,
                "title": field.synonym or field.identifier,
                "data_type": field.data_type,
                "data_type_title": field.get_data_type_display(),
                "used": field.pk in used_field_ids,
            }
        )
    return {
        "id": document_form.pk,
        "document": document_form.document_id,
        "title": document_form.title,
        "columns": document_form.columns,
        "items": items,
        "header_items": [item for item in items if item["field_section"] == DocumentFieldMetadata.SECTION_HEADER],
        "table_items": [item for item in items if item["field_section"] == DocumentFieldMetadata.SECTION_TABLE],
        "available_fields": available_fields,
        "available_header_fields": [item for item in available_fields if item["section"] == DocumentFieldMetadata.SECTION_HEADER],
        "available_table_fields": [item for item in available_fields if item["section"] == DocumentFieldMetadata.SECTION_TABLE],
    }


def _document_field_payload(field):
    return {
        "id": field.pk,
        "document": field.document_id,
        "section": field.section,
        "identifier": field.identifier,
        "synonym": field.synonym,
        "data_type": field.data_type,
        "data_type_title": field.get_data_type_display(),
        "length": field.length,
        "precision": field.precision,
        "required": field.required,
        "default_value": field.default_value,
        "related_directory": field.related_directory_id or "",
        "related_directory_title": str(field.related_directory) if field.related_directory_id else "",
        "related_document": field.related_document_id or "",
        "related_document_title": str(field.related_document) if field.related_document_id else "",
        "related_enumeration": field.related_enumeration_id or "",
        "related_enumeration_title": str(field.related_enumeration) if field.related_enumeration_id else "",
        "position": field.position,
        "title": field.synonym or field.identifier,
    }


def _journal_document_payload(item):
    return {
        "id": item.pk,
        "document_type": item.document_type_id,
        "document_identifier": item.document_type.identifier,
        "title": item.document_type.synonym or item.document_type.identifier,
        "sort_order": item.sort_order,
    }


def _journal_column_payload(column):
    return {
        "id": column.pk,
        "identifier": column.identifier,
        "title": column.title,
        "source_type": column.source_type,
        "source_type_title": column.get_source_type_display(),
        "source_field": column.source_field,
        "document_field": column.document_field_id or "",
        "document_field_title": str(column.document_field) if column.document_field_id else "",
        "expression": column.expression,
        "width": column.width,
        "sort_order": column.sort_order,
        "is_visible": column.is_visible,
    }


def _journal_payload(journal):
    return {
        "id": journal.pk,
        "identifier": journal.identifier,
        "synonym": journal.synonym,
        "comment": journal.comment,
        "journal_type": journal.journal_type,
        "description": journal.description,
        "documents": [_journal_document_payload(item) for item in journal.documents.select_related("document_type").all()],
        "columns": [_journal_column_payload(column) for column in journal.columns.select_related("document_field").all()],
        "forms_metadata": journal.forms_metadata,
        "module_metadata": journal.module_metadata,
        "tree_title": journal.synonym or journal.identifier,
        "node_id": f"journal:{journal.pk}",
    }


def _attribute_payload(attribute):
    return {
        "id": attribute.pk,
        "directory": attribute.directory_id,
        "identifier": attribute.identifier,
        "synonym": attribute.synonym,
        "comment": attribute.comment,
        "value_type": attribute.value_type,
        "value_type_title": attribute.get_value_type_display(),
        "length": attribute.length,
        "precision": attribute.precision,
        "unlimited": attribute.unlimited,
        "related_directory": attribute.related_directory_id or "",
        "related_directory_title": str(attribute.related_directory) if attribute.related_directory_id else "",
        "related_enumeration": attribute.related_enumeration_id or "",
        "related_enumeration_title": str(attribute.related_enumeration) if attribute.related_enumeration_id else "",
        "position": attribute.position,
        "title": attribute.synonym or attribute.identifier,
    }


def _enumeration_value_payload(value):
    return {
        "id": value.pk,
        "enumeration": value.enumeration_id,
        "identifier": value.identifier,
        "synonym": value.synonym,
        "presentation": value.synonym,
        "comment": value.comment,
        "sort_order": value.sort_order,
        "is_active": value.is_active,
        "title": value.synonym or value.identifier,
    }


def _enumeration_payload(enumeration):
    return {
        "id": enumeration.pk,
        "identifier": enumeration.identifier,
        "synonym": enumeration.synonym,
        "comment": enumeration.comment,
        "description": enumeration.description,
        "values": [_enumeration_value_payload(value) for value in enumeration.values.all()],
        "tree_title": enumeration.synonym or enumeration.identifier,
        "node_id": f"enumeration:{enumeration.pk}",
    }


def _enumeration_detail(enumeration):
    payload = _enumeration_payload(enumeration)
    return {
        "title": payload["tree_title"],
        "system_name": enumeration.identifier,
        "object_type": "Перечислення",
        "app_label": "configurator",
        "model_name": "MetadataEnumeration",
        "fields": [],
        "permissions": [],
        "description": enumeration.comment,
        "enumeration": payload,
    }


def _next_attribute_identifier(directory):
    index = 1
    while DirectoryAttribute.objects.filter(
        directory=directory,
        identifier__iexact=f"НовийРеквізит{index}",
    ).exists():
        index += 1
    return f"НовийРеквізит{index}"


def _next_directory_identifier():
    index = 1
    while Directory.objects.filter(identifier__iexact=f"НовийДовідник{index}").exists():
        index += 1
    return f"НовийДовідник{index}"


def _next_document_identifier():
    index = 1
    while DocumentMetadata.objects.filter(identifier__iexact=f"НовийДокумент{index}").exists():
        index += 1
    return f"НовийДокумент{index}"


def _next_journal_identifier():
    index = 1
    while MetadataJournal.objects.filter(identifier__iexact=f"НовийЖурнал{index}").exists():
        index += 1
    return f"НовийЖурнал{index}"


def _next_document_field_identifier(document, section):
    index = 1
    while DocumentFieldMetadata.objects.filter(
        document=document,
        section=section,
        identifier__iexact=f"НовийРеквізит{index}",
    ).exists():
        index += 1
    return f"НовийРеквізит{index}"


def _directory_choices(exclude_id=None):
    queryset = Directory.objects.order_by("identifier")
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return [
        {
            "value": directory.pk,
            "title": directory.synonym or directory.identifier,
        }
        for directory in queryset
    ]


def _value_type_choices():
    return _choices_payload(Constant.VALUE_TYPE_CHOICES)


def _choices_payload(choices):
    return [{"value": value, "title": title} for value, title in choices]


def _document_data_type_choices():
    return [
        {"value": value, "title": title}
        for value, title in DocumentFieldMetadata.DATA_TYPE_CHOICES
    ]


def _document_periodicity_choices():
    return [
        {"value": value, "title": title}
        for value, title in DocumentMetadata.PERIODICITY_CHOICES
    ]


def _document_choices(exclude_id=None):
    queryset = DocumentMetadata.objects.order_by("identifier")
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return [{"value": document.pk, "title": document.synonym or document.identifier} for document in queryset]


def _journal_type_choices():
    return [{"value": value, "title": title} for value, title in MetadataJournal.TYPE_CHOICES]


def _journal_source_type_choices():
    return [{"value": value, "title": title} for value, title in MetadataJournalColumn.SOURCE_TYPE_CHOICES]


def _document_field_choices():
    return [
        {
            "value": field.pk,
            "title": f"{field.document.synonym or field.document.identifier}: {field.synonym or field.identifier}",
            "document": field.document_id,
            "identifier": field.identifier,
        }
        for field in DocumentFieldMetadata.objects.select_related("document").order_by("document__identifier", "section", "position", "id")
    ]


def _enumeration_choices(exclude_id=None):
    queryset = MetadataEnumeration.objects.order_by("identifier")
    if exclude_id:
        queryset = queryset.exclude(pk=exclude_id)
    return [{"value": enumeration.pk, "title": enumeration.synonym or enumeration.identifier} for enumeration in queryset]


def _next_enumeration_identifier():
    index = 1
    while MetadataEnumeration.objects.filter(identifier__iexact=f"НовеПеречислення{index}").exists():
        index += 1
    return f"НовеПеречислення{index}"


def _next_enumeration_value_identifier(enumeration):
    index = 1
    while MetadataEnumerationValue.objects.filter(enumeration=enumeration, identifier__iexact=f"НовеЗначення{index}").exists():
        index += 1
    return f"НовеЗначення{index}"


def _model_title(model):
    return str(model._meta.verbose_name_plural or model._meta.verbose_name or model.__name__)


def _classify_model(model):
    opts = model._meta
    object_name = opts.object_name.lower()
    search_text = " ".join(
        [
            opts.app_label,
            opts.object_name,
            str(opts.verbose_name),
            str(opts.verbose_name_plural),
        ]
    ).lower()

    if opts.app_label == "configurator" and object_name in {"constant", "constantvalue"}:
        return "constants"
    if opts.app_label == "users" or object_name == "user":
        return "users"
    if opts.app_label == "auth" or object_name in {"permission", "group", "configuratoraccess"}:
        return "rights"
    if opts.app_label in SYSTEM_SETTINGS_APPS or "налашту" in search_text:
        return "settings"
    if "plan" in object_name and "account" in object_name or "план рах" in search_text:
        return "chart_of_accounts"
    if any(marker in search_text for marker in ("document", "документ", "invoice", "рахунок", "акт", "order", "замовлен", "statement", "виписк")):
        return "documents"
    if any(marker in search_text for marker in ("journal", "журнал", "news", "новин")):
        return "journals"
    if any(marker in search_text for marker in ("report", "звіт")):
        return "reports"
    if any(marker in search_text for marker in ("processing", "обробк", "task", "завдан")):
        return "processings"
    if any(marker in search_text for marker in ("register", "регістр", "entry", "проводк")):
        return "registers"
    return "directories"


def _app_title(app_label):
    try:
        return apps.get_app_config(app_label).verbose_name
    except LookupError:
        return app_label


def _relation_title(field):
    if not getattr(field, "is_relation", False):
        return ""
    related_model = getattr(field, "related_model", None)
    if related_model is None:
        return ""
    return f"{related_model._meta.app_label}.{related_model._meta.object_name}"


def _field_type(field):
    if hasattr(field, "get_internal_type"):
        return field.get_internal_type()
    return field.__class__.__name__


def _field_required(field):
    if getattr(field, "auto_created", False) or getattr(field, "primary_key", False):
        return False
    return not getattr(field, "blank", False) and not getattr(field, "null", False)


def _model_fields(model):
    fields = []
    for field in model._meta.get_fields():
        if getattr(field, "auto_created", False) and not getattr(field, "concrete", False):
            continue
        fields.append(
            {
                "title": str(getattr(field, "verbose_name", "") or field.name),
                "system_name": field.name,
                "type": _field_type(field),
                "required": "Так" if _field_required(field) else "Ні",
                "blank": "Так" if getattr(field, "blank", False) else "Ні",
                "null": "Так" if getattr(field, "null", False) else "Ні",
                "relation": _relation_title(field),
            }
        )
    return fields


def _model_permissions(model):
    permissions = Permission.objects.filter(
        content_type__app_label=model._meta.app_label,
        content_type__model=model._meta.model_name,
    ).order_by("codename")
    return [{"codename": permission.codename, "name": permission.name} for permission in permissions]


def _branch_detail(branch_id, title, children_count):
    description = f"Об'єктів у гілці: {children_count}"
    if branch_id == "constants":
        description = "Опис констант конфігурації. Значення констант зберігаються окремо для режиму програми."
    elif branch_id == "directories":
        description = "Опис довідників конфігурації. Дані елементів довідників зберігаються окремо від metadata."
    elif branch_id == "enumerations":
        description = "Опис перечислень конфігурації. Значення перечислень доступні для реквізитів metadata-об'єктів."
    return {
        "title": title,
        "system_name": branch_id,
        "object_type": "Гілка конфігурації",
        "app_label": "",
        "model_name": "",
        "fields": [],
        "permissions": [],
        "description": description,
    }


def _app_detail(branch_id, app_label, children_count):
    return {
        "title": _app_title(app_label),
        "system_name": app_label,
        "object_type": "Підсистема Django",
        "app_label": app_label,
        "model_name": "",
        "fields": [],
        "permissions": [],
        "description": f"Гілка: {dict(CONFIGURATION_BRANCHES).get(branch_id, branch_id)}. Моделей: {children_count}",
    }


def _model_detail(model, object_type):
    opts = model._meta
    return {
        "title": _model_title(model),
        "system_name": f"{opts.app_label}.{opts.object_name}",
        "object_type": object_type,
        "app_label": opts.app_label,
        "model_name": opts.object_name,
        "fields": _model_fields(model),
        "permissions": _model_permissions(model),
        "description": "",
    }


def _constant_detail(constant):
    payload = _constant_payload(constant)
    return {
        "title": payload["tree_title"],
        "system_name": constant.identifier,
        "object_type": "Константа",
        "app_label": "configurator",
        "model_name": "Constant",
        "fields": [],
        "permissions": [],
        "description": constant.comment,
        "constant": payload,
    }


def _directory_detail(directory):
    payload = _directory_payload(directory)
    return {
        "title": payload["tree_title"],
        "system_name": directory.identifier,
        "object_type": "Довідник",
        "app_label": "configurator",
        "model_name": "Directory",
        "fields": [],
        "permissions": [],
        "description": directory.comment,
        "directory": payload,
    }


def _document_detail(document):
    payload = _document_payload(document)
    return {
        "title": payload["tree_title"],
        "system_name": document.identifier,
        "object_type": "Документ",
        "app_label": "configurator",
        "model_name": "DocumentMetadata",
        "fields": [],
        "permissions": [],
        "description": document.comment,
        "document": payload,
    }


def _journal_detail(journal):
    payload = _journal_payload(journal)
    return {
        "title": payload["tree_title"],
        "system_name": journal.identifier,
        "object_type": "Журнал",
        "app_label": "configurator",
        "model_name": "MetadataJournal",
        "fields": [],
        "permissions": [],
        "description": journal.comment,
        "journal": payload,
    }


def _build_configuration_tree():
    node_details = {}

    tree = []
    active_node_id = "branch:constants"

    for branch_id, branch_title in CONFIGURATION_BRANCHES:
        app_nodes = []
        if branch_id == "constants":
            for constant in Constant.objects.order_by("identifier"):
                node_id = f"constant:{constant.pk}"
                node_details[node_id] = _constant_detail(constant)
                app_nodes.append(
                    {
                        "id": node_id,
                        "title": constant.synonym or constant.identifier,
                        "kind": "constant",
                        "can_expand": False,
                        "children": [],
                    }
                )

            branch_node_id = f"branch:{branch_id}"
            node_details[branch_node_id] = _branch_detail(branch_id, branch_title, len(app_nodes))
            tree.append(
                {
                    "id": branch_node_id,
                    "title": branch_title,
                    "kind": "branch",
                    "can_expand": True,
                    "children": app_nodes,
                }
            )
            continue

        if branch_id == "directories":
            for directory in Directory.objects.order_by("identifier"):
                node_id = f"directory:{directory.pk}"
                node_details[node_id] = _directory_detail(directory)
                app_nodes.append(
                    {
                        "id": node_id,
                        "title": directory.synonym or directory.identifier,
                        "kind": "directory",
                        "can_expand": False,
                        "children": [],
                    }
                )

            branch_node_id = f"branch:{branch_id}"
            node_details[branch_node_id] = _branch_detail(branch_id, branch_title, len(app_nodes))
            tree.append(
                {
                    "id": branch_node_id,
                    "title": branch_title,
                    "kind": "branch",
                    "can_expand": True,
                    "children": app_nodes,
                }
            )
            continue

        if branch_id == "documents":
            for document in DocumentMetadata.objects.order_by("identifier"):
                node_id = f"document:{document.pk}"
                node_details[node_id] = _document_detail(document)
                app_nodes.append(
                    {
                        "id": node_id,
                        "title": document.synonym or document.identifier,
                        "kind": "document",
                        "can_expand": False,
                        "children": [],
                    }
                )

            branch_node_id = f"branch:{branch_id}"
            node_details[branch_node_id] = _branch_detail(branch_id, branch_title, len(app_nodes))
            tree.append(
                {
                    "id": branch_node_id,
                    "title": branch_title,
                    "kind": "branch",
                    "can_expand": True,
                    "children": app_nodes,
                }
            )
            continue

        if branch_id == "journals":
            for journal in MetadataJournal.objects.order_by("identifier"):
                node_id = f"journal:{journal.pk}"
                node_details[node_id] = _journal_detail(journal)
                app_nodes.append(
                    {
                        "id": node_id,
                        "title": journal.synonym or journal.identifier,
                        "kind": "journal",
                        "can_expand": False,
                        "children": [],
                    }
                )

            branch_node_id = f"branch:{branch_id}"
            node_details[branch_node_id] = _branch_detail(branch_id, branch_title, len(app_nodes))
            tree.append(
                {
                    "id": branch_node_id,
                    "title": branch_title,
                    "kind": "branch",
                    "can_expand": True,
                    "children": app_nodes,
                }
            )
            continue

        if branch_id == "enumerations":
            for enumeration in MetadataEnumeration.objects.order_by("identifier"):
                node_id = f"enumeration:{enumeration.pk}"
                node_details[node_id] = _enumeration_detail(enumeration)
                app_nodes.append(
                    {
                        "id": node_id,
                        "title": enumeration.synonym or enumeration.identifier,
                        "kind": "enumeration",
                        "can_expand": False,
                        "children": [],
                    }
                )

            branch_node_id = f"branch:{branch_id}"
            node_details[branch_node_id] = _branch_detail(branch_id, branch_title, len(app_nodes))
            tree.append(
                {
                    "id": branch_node_id,
                    "title": branch_title,
                    "kind": "branch",
                    "can_expand": True,
                    "children": app_nodes,
                }
            )
            continue

        branch_node_id = f"branch:{branch_id}"
        node_details[branch_node_id] = _branch_detail(branch_id, branch_title, 0)
        tree.append(
            {
                "id": branch_node_id,
                "title": branch_title,
                "kind": "branch",
                "can_expand": True,
                "children": app_nodes,
            }
        )

    if not active_node_id and tree:
        active_node_id = tree[0]["id"]
    return tree, node_details, active_node_id


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
def index(request):
    selected_base = InformationBase.objects.filter(
        pk=request.session.get(SESSION_INFOBASE_ID),
        is_active=True,
    ).first()
    if selected_base is None:
        return redirect("enterprise:infobase_select")
    configuration_tree, node_details, active_node_id = _build_configuration_tree()
    return render(
        request,
        "configurator/index.html",
        {
            "title": "Конфігуратор",
            "selected_base": selected_base,
            "configuration_tree": configuration_tree,
            "node_details": node_details,
            "active_node_id": active_node_id,
            "constant_value_type_choices": _value_type_choices(),
            "next_constant_identifier": _next_constant_identifier(),
            "next_directory_identifier": _next_directory_identifier(),
            "directory_choices": _directory_choices(),
            "next_document_identifier": _next_document_identifier(),
            "document_data_type_choices": _document_data_type_choices(),
            "document_periodicity_choices": _document_periodicity_choices(),
            "document_choices": _document_choices(),
            "next_journal_identifier": _next_journal_identifier(),
            "journal_type_choices": _journal_type_choices(),
            "journal_source_type_choices": _journal_source_type_choices(),
            "document_field_choices": _document_field_choices(),
            "next_enumeration_identifier": _next_enumeration_identifier(),
            "enumeration_choices": _enumeration_choices(),
        },
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_constant(request):
    constant_id = request.POST.get("id")
    instance = get_object_or_404(Constant, pk=constant_id) if constant_id else None
    form = ConstantForm(request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse(
            {
                "ok": False,
                "errors": {
                    field: [error["message"] for error in errors]
                    for field, errors in form.errors.get_json_data().items()
                },
            },
            status=400,
        )

    constant = form.save()
    return JsonResponse(
        {
            "ok": True,
            "constant": _constant_payload(constant),
            "detail": _constant_detail(constant),
            "next_identifier": _next_constant_identifier(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_constant(request):
    constant = get_object_or_404(Constant, pk=request.POST.get("id"))
    constant.delete()
    return JsonResponse(
        {
            "ok": True,
            "next_identifier": _next_constant_identifier(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_enumeration(request):
    enumeration_id = request.POST.get("id")
    instance = get_object_or_404(MetadataEnumeration, pk=enumeration_id) if enumeration_id else None
    module = MetadataEnumerationModule(user=request.user, request=request)
    enumeration, form = module.save(request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "enumeration": _enumeration_payload(enumeration),
            "detail": _enumeration_detail(enumeration),
            "next_identifier": _next_enumeration_identifier(),
            "enumeration_choices": _enumeration_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_enumeration(request):
    enumeration = get_object_or_404(MetadataEnumeration, pk=request.POST.get("id"))
    module = MetadataEnumerationModule(user=request.user, request=request)
    dependencies = module.delete(enumeration)
    if dependencies:
        return JsonResponse({"ok": False, "errors": {"__all__": dependencies}}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "next_identifier": _next_enumeration_identifier(),
            "enumeration_choices": _enumeration_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_enumeration_value(request):
    enumeration = get_object_or_404(MetadataEnumeration, pk=request.POST.get("enumeration"))
    value_id = request.POST.get("id")
    instance = get_object_or_404(MetadataEnumerationValue, pk=value_id, enumeration=enumeration) if value_id else None
    module = MetadataEnumerationModule(user=request.user, request=request)
    value, form = module.save_value(request.POST, enumeration, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    enumeration.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "value": _enumeration_value_payload(value),
            "enumeration": _enumeration_payload(enumeration),
            "detail": _enumeration_detail(enumeration),
            "next_identifier": _next_enumeration_value_identifier(enumeration),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_enumeration_value(request):
    enumeration = get_object_or_404(MetadataEnumeration, pk=request.POST.get("enumeration"))
    value = get_object_or_404(MetadataEnumerationValue, pk=request.POST.get("id"), enumeration=enumeration)
    module = MetadataEnumerationModule(user=request.user, request=request)
    dependencies = module.delete_value(value)
    if dependencies:
        return JsonResponse({"ok": False, "errors": {"__all__": dependencies}}, status=400)
    enumeration.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "enumeration": _enumeration_payload(enumeration),
            "detail": _enumeration_detail(enumeration),
            "next_identifier": _next_enumeration_value_identifier(enumeration),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_enumeration_value(request):
    enumeration = get_object_or_404(MetadataEnumeration, pk=request.POST.get("enumeration"))
    value = get_object_or_404(MetadataEnumerationValue, pk=request.POST.get("id"), enumeration=enumeration)
    module = MetadataEnumerationModule(user=request.user, request=request)
    try:
        module.move_value(value, request.POST.get("direction"))
    except ValidationError as error:
        return JsonResponse({"ok": False, "errors": {"__all__": error.messages}}, status=400)
    enumeration.refresh_from_db()
    return JsonResponse({"ok": True, "enumeration": _enumeration_payload(enumeration), "detail": _enumeration_detail(enumeration)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def sort_enumeration_values(request):
    enumeration = get_object_or_404(MetadataEnumeration, pk=request.POST.get("enumeration"))
    module = MetadataEnumerationModule(user=request.user, request=request)
    module.sort_values_by_presentation(enumeration)
    enumeration.refresh_from_db()
    return JsonResponse({"ok": True, "enumeration": _enumeration_payload(enumeration), "detail": _enumeration_detail(enumeration)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_directory(request):
    directory_id = request.POST.get("id")
    instance = get_object_or_404(Directory, pk=directory_id) if directory_id else None
    form = DirectoryForm(request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse(
            {
                "ok": False,
                "errors": {
                    field: [error["message"] for error in errors]
                    for field, errors in form.errors.get_json_data().items()
                },
            },
            status=400,
        )

    directory = form.save(commit=False)
    if not directory.attributes:
        directory.attributes = []
    if not directory.forms_metadata:
        directory.forms_metadata = {
            "description": None,
            "item_form": None,
            "group_form": None,
            "list_forms": [],
        }
    directory.save()
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
            "next_identifier": _next_directory_identifier(),
            "directory_choices": _directory_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_directory_list_form(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("directory"))
    form_id = str(request.POST.get("form_id") or "").strip()
    form_kind = str(request.POST.get("form_kind") or "list").strip()
    metadata_key = {"list": "list_forms", "selection": "selection_forms"}.get(form_kind)
    if not metadata_key:
        return JsonResponse({"ok": False, "errors": {"form_kind": ["Невідомий тип форми."]}}, status=400)
    title = str(request.POST.get("title") or "").strip()
    try:
        columns = max(1, min(4, int(request.POST.get("columns") or 1)))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "errors": {"columns": ["Кількість колонок має бути числом."]}}, status=400)

    try:
        fields = json.loads(request.POST.get("fields") or "[]")
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "errors": {"fields": ["Некоректний склад полів форми."]}}, status=400)
    if not title:
        return JsonResponse({"ok": False, "errors": {"title": ["Вкажіть назву форми."]}}, status=400)
    if not isinstance(fields, list) or not fields:
        return JsonResponse({"ok": False, "errors": {"fields": ["Додайте хоча б одне поле до форми."]}}, status=400)

    allowed = {"code", "name", "parent", "is_group"}
    allowed.update(str(attribute.pk) for attribute in directory.requisites.all())
    clean_fields = []
    for index, field in enumerate(fields):
        if not isinstance(field, dict):
            continue
        source = str(field.get("source") or "").strip()
        if source not in allowed:
            return JsonResponse({"ok": False, "errors": {"fields": [f"Невідоме поле у рядку {index + 1}."]}}, status=400)
        try:
            width = max(60, min(600, int(field.get("width") or 180)))
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "errors": {"fields": [f"Некоректна ширина у рядку {index + 1}."]}}, status=400)
        clean_fields.append({
            "source": source,
            "title": str(field.get("title") or "").strip(),
            "width": width,
            "visible": bool(field.get("visible", True)),
        })
    if not clean_fields:
        return JsonResponse({"ok": False, "errors": {"fields": ["Додайте хоча б одне коректне поле до форми."]}}, status=400)

    metadata = directory.forms_metadata if isinstance(directory.forms_metadata, dict) else {}
    list_forms = metadata.get(metadata_key) if isinstance(metadata.get(metadata_key), list) else []
    if not form_id:
        form_id = f"{form_kind}_form_{uuid.uuid4().hex[:12]}"
    payload = {"id": form_id, "title": title, "columns": columns, "fields": clean_fields}
    replaced = False
    for index, item in enumerate(list_forms):
        if isinstance(item, dict) and str(item.get("id")) == form_id:
            list_forms[index] = payload
            replaced = True
            break
    if not replaced:
        list_forms.append(payload)
    metadata.update({metadata_key: list_forms})
    directory.forms_metadata = metadata
    directory.save(update_fields=("forms_metadata", "updated_at"))
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
            "list_form": payload,
        }
    )


def _directory_delete_dependencies(directory):
    dependencies = []
    children = list(directory.subordinate_directories.order_by("identifier"))
    if children:
        dependencies.append(
            "Підпорядковані довідники: "
            + ", ".join(child.synonym or child.identifier for child in children)
        )
    for other in Directory.objects.exclude(pk=directory.pk):
        if _metadata_mentions_directory(other.attributes, directory) or _metadata_mentions_directory(other.forms_metadata, directory):
            dependencies.append(f"Metadata довідника «{other.synonym or other.identifier}» посилається на цей довідник.")

    for model in apps.get_models():
        for field in model._meta.get_fields():
            if (
                getattr(field, "concrete", False)
                and getattr(field, "is_relation", False)
                and getattr(field, "related_model", None) is Directory
                and model is not Directory
            ):
                if model is DirectoryAttribute and field.name == "directory":
                    continue
                filter_kwargs = {field.name: directory}
                if model.objects.filter(**filter_kwargs).exists():
                    dependencies.append(f"{model._meta.verbose_name_plural}: є записи, що посилаються на цей довідник.")
    return dependencies


def _metadata_mentions_directory(value, directory):
    if isinstance(value, dict):
        reference_values = {
            value.get("directory"),
            value.get("directory_id"),
            value.get("directory_identifier"),
            value.get("reference"),
        }
        if directory.pk in reference_values or str(directory.pk) in reference_values or directory.identifier in reference_values:
            return True
        return any(_metadata_mentions_directory(item, directory) for item in value.values())
    if isinstance(value, list):
        return any(_metadata_mentions_directory(item, directory) for item in value)
    return False


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_directory(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("id"))
    dependencies = _directory_delete_dependencies(directory)
    if dependencies:
        return JsonResponse(
            {
                "ok": False,
                "errors": {"__all__": ["Неможливо видалити довідник, бо є залежності.", *dependencies]},
            },
            status=400,
        )
    directory.delete()
    return JsonResponse(
        {
            "ok": True,
            "next_identifier": _next_directory_identifier(),
            "directory_choices": _directory_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_directory_attribute(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("directory"))
    attribute_id = request.POST.get("id")
    instance = get_object_or_404(DirectoryAttribute, pk=attribute_id, directory=directory) if attribute_id else None
    form = DirectoryAttributeForm(request.POST, instance=instance, directory=directory)
    if not form.is_valid():
        return JsonResponse(
            {
                "ok": False,
                "errors": {
                    field: [error["message"] for error in errors]
                    for field, errors in form.errors.get_json_data().items()
                },
            },
            status=400,
        )

    attribute = form.save(commit=False)
    attribute.directory = directory
    if attribute.position == 0:
        last_attribute = directory.requisites.order_by("-position", "-id").first()
        attribute.position = (last_attribute.position if last_attribute else 0) + 1
    attribute.save()
    directory = Directory.objects.get(pk=directory.pk)
    return JsonResponse(
        {
            "ok": True,
            "attribute": _attribute_payload(attribute),
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
            "next_identifier": _next_attribute_identifier(directory),
        }
    )


def _attribute_delete_dependencies(attribute):
    dependencies = []
    directory = attribute.directory
    if attribute.element_form_items.exists():
        dependencies.append("Форма елемента цього довідника посилається на реквізит.")
    if _metadata_mentions_attribute(directory.forms_metadata, attribute):
        dependencies.append("Форми цього довідника посилаються на реквізит.")
    for other in Directory.objects.exclude(pk=directory.pk):
        if _metadata_mentions_attribute(other.forms_metadata, attribute) or _metadata_mentions_attribute(other.attributes, attribute):
            dependencies.append(f"Metadata довідника «{other.synonym or other.identifier}» посилається на реквізит.")
    return dependencies


def _metadata_mentions_attribute(value, attribute):
    if isinstance(value, dict):
        reference_values = {
            value.get("attribute"),
            value.get("attribute_id"),
            value.get("attribute_identifier"),
            value.get("requisite"),
            value.get("requisite_id"),
            value.get("field"),
        }
        if attribute.pk in reference_values or str(attribute.pk) in reference_values or attribute.identifier in reference_values:
            return True
        return any(_metadata_mentions_attribute(item, attribute) for item in value.values())
    if isinstance(value, list):
        return any(_metadata_mentions_attribute(item, attribute) for item in value)
    return False


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_directory_attribute(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("directory"))
    attribute = get_object_or_404(DirectoryAttribute, pk=request.POST.get("id"), directory=directory)
    dependencies = _attribute_delete_dependencies(attribute)
    if dependencies:
        return JsonResponse(
            {
                "ok": False,
                "errors": {"__all__": ["Неможливо видалити реквізит, бо є залежності.", *dependencies]},
            },
            status=400,
        )

    attribute.delete()
    for position, item in enumerate(directory.requisites.order_by("position", "id"), start=1):
        if item.position != position:
            item.position = position
            item.save(update_fields=["position"])
    directory.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
            "next_identifier": _next_attribute_identifier(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_directory_attribute(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("directory"))
    attribute = get_object_or_404(DirectoryAttribute, pk=request.POST.get("id"), directory=directory)
    direction = request.POST.get("direction")
    attributes = list(directory.requisites.order_by("position", "id"))
    index = next((i for i, item in enumerate(attributes) if item.pk == attribute.pk), None)
    if index is None or direction not in {"up", "down"}:
        return JsonResponse({"ok": False, "errors": {"__all__": ["Неможливо змінити порядок реквізиту."]}}, status=400)
    target_index = index - 1 if direction == "up" else index + 1
    if target_index < 0 or target_index >= len(attributes):
        return JsonResponse(
            {
                "ok": True,
                "directory": _directory_payload(directory),
                "detail": _directory_detail(directory),
            }
        )

    attributes[index], attributes[target_index] = attributes[target_index], attributes[index]
    for position, item in enumerate(attributes, start=1):
        if item.position != position:
            item.position = position
            item.save(update_fields=["position"])
    directory.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def open_directory_element_form(request):
    directory = get_object_or_404(Directory, pk=request.POST.get("directory"))
    module = DirectoryMetadataModule(user=request.user, request=request)
    module.get_or_create_element_form(directory)
    directory.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_directory_element_form(request):
    element_form = get_object_or_404(
        DirectoryElementFormMetadata.objects.select_related("directory"),
        pk=request.POST.get("id"),
    )
    module = DirectoryMetadataModule(user=request.user, request=request)
    element_form, form = module.save_element_form(request.POST, element_form)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    element_form.refresh_from_db()
    directory = element_form.directory
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_directory_element_form_item(request):
    element_form = get_object_or_404(
        DirectoryElementFormMetadata.objects.select_related("directory"),
        pk=request.POST.get("form"),
    )
    item_id = request.POST.get("id")
    instance = (
        get_object_or_404(DirectoryElementFormItem, pk=item_id, form=element_form)
        if item_id
        else None
    )
    module = DirectoryMetadataModule(user=request.user, request=request)
    item, form = module.save_element_form_item(request.POST, element_form, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    element_form.refresh_from_db()
    directory = element_form.directory
    return JsonResponse(
        {
            "ok": True,
            "item": _directory_element_form_item_payload(item),
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_directory_element_form_item(request):
    element_form = get_object_or_404(
        DirectoryElementFormMetadata.objects.select_related("directory"),
        pk=request.POST.get("form"),
    )
    item = get_object_or_404(DirectoryElementFormItem, pk=request.POST.get("id"), form=element_form)
    module = DirectoryMetadataModule(user=request.user, request=request)
    module.delete_element_form_item(item)
    element_form.refresh_from_db()
    directory = element_form.directory
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_directory_element_form_item(request):
    element_form = get_object_or_404(
        DirectoryElementFormMetadata.objects.select_related("directory"),
        pk=request.POST.get("form"),
    )
    item = get_object_or_404(DirectoryElementFormItem, pk=request.POST.get("id"), form=element_form)
    module = DirectoryMetadataModule(user=request.user, request=request)
    try:
        module.move_element_form_item(item, request.POST.get("direction"))
    except ValidationError as error:
        return JsonResponse({"ok": False, "errors": {"__all__": error.messages}}, status=400)
    element_form.refresh_from_db()
    directory = element_form.directory
    return JsonResponse(
        {
            "ok": True,
            "directory": _directory_payload(directory),
            "detail": _directory_detail(directory),
        }
    )


def _form_errors(form):
    return {
        field: [error["message"] for error in errors]
        for field, errors in form.errors.get_json_data().items()
    }


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_document(request):
    document_id = request.POST.get("id")
    instance = get_object_or_404(DocumentMetadata, pk=document_id) if document_id else None
    module = DocumentMetadataModule(user=request.user, request=request)
    document, form = module.save(request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)

    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
            "next_identifier": _next_document_identifier(),
            "document_choices": _document_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def copy_document(request):
    source = get_object_or_404(DocumentMetadata, pk=request.POST.get("id"))
    module = DocumentMetadataModule(user=request.user, request=request)
    document = module.copy(source)
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
            "next_identifier": _next_document_identifier(),
            "document_choices": _document_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_document(request):
    document = get_object_or_404(DocumentMetadata, pk=request.POST.get("id"))
    module = DocumentMetadataModule(user=request.user, request=request)
    dependencies = module.delete(document)
    if dependencies:
        return JsonResponse(
            {
                "ok": False,
                "errors": {"__all__": ["Неможливо видалити документ, бо є залежності.", *dependencies]},
            },
            status=400,
        )
    return JsonResponse(
        {
            "ok": True,
            "next_identifier": _next_document_identifier(),
            "document_choices": _document_choices(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_document_field(request):
    document = get_object_or_404(DocumentMetadata, pk=request.POST.get("document"))
    field_id = request.POST.get("id")
    instance = get_object_or_404(DocumentFieldMetadata, pk=field_id, document=document) if field_id else None
    module = DocumentMetadataModule(user=request.user, request=request)
    field, form = module.save_field(request.POST, document=document, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    document = DocumentMetadata.objects.get(pk=document.pk)
    return JsonResponse(
        {
            "ok": True,
            "field": _document_field_payload(field),
            "document": _document_payload(document),
            "detail": _document_detail(document),
            "next_identifier": _next_document_field_identifier(document, field.section),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_document_field(request):
    document = get_object_or_404(DocumentMetadata, pk=request.POST.get("document"))
    field = get_object_or_404(DocumentFieldMetadata, pk=request.POST.get("id"), document=document)
    module = DocumentMetadataModule(user=request.user, request=request)
    module.delete_field(field)
    document = DocumentMetadata.objects.get(pk=document.pk)
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
            "next_identifier": _next_document_field_identifier(document, request.POST.get("section") or DocumentFieldMetadata.SECTION_HEADER),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_document_field(request):
    document = get_object_or_404(DocumentMetadata, pk=request.POST.get("document"))
    field = get_object_or_404(DocumentFieldMetadata, pk=request.POST.get("id"), document=document)
    direction = request.POST.get("direction")
    if direction not in {"up", "down"}:
        return JsonResponse({"ok": False, "errors": {"__all__": ["Неможливо змінити порядок реквізиту."]}}, status=400)
    module = DocumentMetadataModule(user=request.user, request=request)
    module.move_field(field, direction)
    document = DocumentMetadata.objects.get(pk=document.pk)
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def open_document_form(request):
    document = get_object_or_404(DocumentMetadata, pk=request.POST.get("document"))
    module = DocumentMetadataModule(user=request.user, request=request)
    module.get_or_create_document_form(document)
    document.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_document_form(request):
    document_form = get_object_or_404(
        DocumentFormMetadata.objects.select_related("document"),
        pk=request.POST.get("id"),
    )
    module = DocumentMetadataModule(user=request.user, request=request)
    document_form, form = module.save_document_form(request.POST, document_form)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    document = document_form.document
    document.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_document_form_item(request):
    document_form = get_object_or_404(
        DocumentFormMetadata.objects.select_related("document"),
        pk=request.POST.get("form"),
    )
    item_id = request.POST.get("id")
    instance = (
        get_object_or_404(DocumentFormItem, pk=item_id, form=document_form)
        if item_id
        else None
    )
    module = DocumentMetadataModule(user=request.user, request=request)
    item, form = module.save_document_form_item(
        request.POST,
        document_form.document,
        document_form,
        instance=instance,
    )
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    document = document_form.document
    document.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "item": _document_form_item_payload(item),
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_document_form_item(request):
    document_form = get_object_or_404(
        DocumentFormMetadata.objects.select_related("document"),
        pk=request.POST.get("form"),
    )
    item = get_object_or_404(DocumentFormItem, pk=request.POST.get("id"), form=document_form)
    module = DocumentMetadataModule(user=request.user, request=request)
    module.delete_document_form_item(item)
    document = document_form.document
    document.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_document_form_item(request):
    document_form = get_object_or_404(
        DocumentFormMetadata.objects.select_related("document"),
        pk=request.POST.get("form"),
    )
    item = get_object_or_404(DocumentFormItem, pk=request.POST.get("id"), form=document_form)
    module = DocumentMetadataModule(user=request.user, request=request)
    try:
        module.move_document_form_item(item, request.POST.get("direction"))
    except ValueError as error:
        return JsonResponse({"ok": False, "errors": {"__all__": [str(error)]}}, status=400)
    document = document_form.document
    document.refresh_from_db()
    return JsonResponse(
        {
            "ok": True,
            "document": _document_payload(document),
            "detail": _document_detail(document),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_journal(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal_id = request.POST.get("id")
    instance = get_object_or_404(MetadataJournal, pk=journal_id) if journal_id else None
    module = MetadataJournalModule(user=request.user, request=request)
    journal, form = module.save(request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "journal": _journal_payload(journal),
            "detail": _journal_detail(journal),
            "next_identifier": _next_journal_identifier(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def copy_journal(request):
    from configurator.metadata.journals import MetadataJournalModule

    source = get_object_or_404(MetadataJournal, pk=request.POST.get("id"))
    module = MetadataJournalModule(user=request.user, request=request)
    journal = module.copy(source)
    return JsonResponse(
        {
            "ok": True,
            "journal": _journal_payload(journal),
            "detail": _journal_detail(journal),
            "next_identifier": _next_journal_identifier(),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_journal(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("id"))
    module = MetadataJournalModule(user=request.user, request=request)
    module.delete(journal)
    return JsonResponse({"ok": True, "next_identifier": _next_journal_identifier()})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def add_journal_document(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    document_type = get_object_or_404(DocumentMetadata, pk=request.POST.get("document_type"))
    module = MetadataJournalModule(user=request.user, request=request)
    module.add_document(journal, document_type)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse({"ok": True, "journal": _journal_payload(journal), "detail": _journal_detail(journal)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def remove_journal_document(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    item = get_object_or_404(MetadataJournalDocument, pk=request.POST.get("id"), journal=journal)
    module = MetadataJournalModule(user=request.user, request=request)
    module.remove_document(item)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse({"ok": True, "journal": _journal_payload(journal), "detail": _journal_detail(journal)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_journal_document(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    item = get_object_or_404(MetadataJournalDocument, pk=request.POST.get("id"), journal=journal)
    direction = request.POST.get("direction")
    if direction not in {"up", "down"}:
        return JsonResponse({"ok": False, "errors": {"__all__": ["Неможливо змінити порядок документа."]}}, status=400)
    module = MetadataJournalModule(user=request.user, request=request)
    module.move_document(item, direction)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse({"ok": True, "journal": _journal_payload(journal), "detail": _journal_detail(journal)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def save_journal_column(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    column_id = request.POST.get("id")
    instance = get_object_or_404(MetadataJournalColumn, pk=column_id, journal=journal) if column_id else None
    module = MetadataJournalModule(user=request.user, request=request)
    column, form = module.save_column(request.POST, journal=journal, instance=instance)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": _form_errors(form)}, status=400)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse(
        {
            "ok": True,
            "column": _journal_column_payload(column),
            "journal": _journal_payload(journal),
            "detail": _journal_detail(journal),
        }
    )


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def delete_journal_column(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    column = get_object_or_404(MetadataJournalColumn, pk=request.POST.get("id"), journal=journal)
    module = MetadataJournalModule(user=request.user, request=request)
    module.delete_column(column)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse({"ok": True, "journal": _journal_payload(journal), "detail": _journal_detail(journal)})


@login_required
@permission_required("configurator.access_configurator", raise_exception=True)
@require_POST
def move_journal_column(request):
    from configurator.metadata.journals import MetadataJournalModule

    journal = get_object_or_404(MetadataJournal, pk=request.POST.get("journal"))
    column = get_object_or_404(MetadataJournalColumn, pk=request.POST.get("id"), journal=journal)
    direction = request.POST.get("direction")
    if direction not in {"up", "down"}:
        return JsonResponse({"ok": False, "errors": {"__all__": ["Неможливо змінити порядок графи."]}}, status=400)
    module = MetadataJournalModule(user=request.user, request=request)
    module.move_column(column, direction)
    journal = MetadataJournal.objects.get(pk=journal.pk)
    return JsonResponse({"ok": True, "journal": _journal_payload(journal), "detail": _journal_detail(journal)})
