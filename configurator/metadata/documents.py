import json

from django.db import IntegrityError, transaction

from configurator.forms import (
    DocumentFieldMetadataForm,
    DocumentFormItemForm,
    DocumentFormMetadataForm,
    DocumentMetadataForm,
)
from configurator.metadata.base import BaseDocumentModule
from configurator.models import (
    DocumentFieldMetadata,
    DocumentFormItem,
    DocumentFormMetadata,
    DocumentInstance,
    DocumentMetadata,
)


class DocumentMetadataModule(BaseDocumentModule):
    def form(self, data=None, instance=None):
        return self.on_form_open(DocumentMetadataForm(data, instance=instance))

    def field_form(self, data=None, instance=None, document=None):
        return DocumentFieldMetadataForm(data, instance=instance, document=document)

    def save(self, data, instance=None):
        form = self.form(data, instance)
        self.before_validate(form)
        if not form.is_valid():
            return None, form
        self.after_validate(form)
        document = form.save(commit=False)
        document = self.before_save(form, document)
        if not document.forms_metadata:
            document.forms_metadata = {
                "document_form": None,
                "description": None,
                "input_based_on": [],
            }
        if not document.module_metadata:
            document.module_metadata = {"module": None}
        document.save()
        self.after_save(document)
        return document, form

    def copy(self, source):
        with transaction.atomic():
            document = DocumentMetadata.objects.create(
                identifier=self._next_copy_identifier(source.identifier),
                synonym=f"{source.synonym or source.identifier} (копія)",
                comment=source.comment,
                journal=source.journal,
                numerator=source.numerator,
                periodicity=source.periodicity,
                number_type=source.number_type,
                number_length=source.number_length,
                auto_numbering=source.auto_numbering,
                unique_control=source.unique_control,
                allow_posting=source.allow_posting,
                auto_delete_movements=source.auto_delete_movements,
                auto_row_numbering=source.auto_row_numbering,
                accounting=source.accounting,
                calculation_accounting=source.calculation_accounting,
                operational_accounting=source.operational_accounting,
                forms_metadata=source.forms_metadata,
                module_metadata=source.module_metadata,
            )
            field_map = {}
            for field in source.fields.order_by("section", "position", "id"):
                copied_field = DocumentFieldMetadata.objects.create(
                    document=document,
                    section=field.section,
                    identifier=field.identifier,
                    synonym=field.synonym,
                    data_type=field.data_type,
                    length=field.length,
                    precision=field.precision,
                    required=field.required,
                    default_value=field.default_value,
                    related_directory=field.related_directory,
                    related_document=field.related_document,
                    related_enumeration=field.related_enumeration,
                    position=field.position,
                )
                field_map[field.pk] = copied_field
            source_form = DocumentFormMetadata.objects.filter(document=source).first()
            if source_form:
                copied_form = DocumentFormMetadata.objects.create(
                    document=document,
                    title=source_form.title,
                    columns=source_form.columns,
                )
                for item in source_form.items.select_related("field").order_by("field__section", "position", "id"):
                    copied_field = field_map.get(item.field_id)
                    if copied_field:
                        DocumentFormItem.objects.create(
                            form=copied_form,
                            field=copied_field,
                            title=item.title,
                            visible=item.visible,
                            width=item.width,
                            position=item.position,
                        )
        return document

    def delete(self, document):
        dependencies = self.delete_dependencies(document)
        if dependencies:
            return dependencies
        self.before_delete(document)
        document.delete()
        self.after_delete(document)
        return []

    def delete_dependencies(self, document):
        dependencies = []
        if DocumentInstance.objects.filter(metadata=document).exists():
            dependencies.append("Уже існують документи цього виду.")
        if DocumentFieldMetadata.objects.filter(related_document=document).exists():
            dependencies.append("Інші реквізити документів посилаються на цей документ.")
        return dependencies

    def save_field(self, data, document, instance=None):
        form = self.field_form(data, instance=instance, document=document)
        if not form.is_valid():
            return None, form
        field = form.save(commit=False)
        field.document = document
        if field.position == 0:
            last_field = document.fields.filter(section=field.section).order_by("-position", "-id").first()
            field.position = (last_field.position if last_field else 0) + 1
        field.save()
        return field, form

    def delete_field(self, field):
        field.delete()
        self._normalize_positions(field.document, field.section)

    def move_field(self, field, direction):
        fields = list(field.document.fields.filter(section=field.section).order_by("position", "id"))
        index = next((i for i, item in enumerate(fields) if item.pk == field.pk), None)
        if index is None:
            return
        target_index = index - 1 if direction == "up" else index + 1
        if target_index < 0 or target_index >= len(fields):
            return
        fields[index], fields[target_index] = fields[target_index], fields[index]
        for position, item in enumerate(fields, start=1):
            if item.position != position:
                item.position = position
                item.save(update_fields=["position"])

    def _normalize_positions(self, document, section):
        for position, field in enumerate(document.fields.filter(section=section).order_by("position", "id"), start=1):
            if field.position != position:
                field.position = position
                field.save(update_fields=["position"])

    def _next_copy_identifier(self, identifier):
        index = 1
        while DocumentMetadata.objects.filter(identifier__iexact=f"{identifier}Копія{index}").exists():
            index += 1
        return f"{identifier}Копія{index}"

    def get_or_create_document_form(self, document):
        form, _created = DocumentFormMetadata.objects.get_or_create(
            document=document,
            defaults={
                "title": document.synonym or document.identifier,
                "columns": 1,
            },
        )
        if _created:
            DocumentFormItem.objects.bulk_create(
                [
                    DocumentFormItem(
                        form=form,
                        item_type=DocumentFormItem.ITEM_FIELD,
                        source_type=DocumentFormItem.SOURCE_SYSTEM,
                        source_key=source_key,
                        title=title,
                        position=position,
                    )
                    for position, (source_key, title) in enumerate(
                        (("number", "Номер"), ("date", "Дата")),
                        start=1,
                    )
                ]
            )
        return form

    def save_document_form(self, data, instance):
        form = DocumentFormMetadataForm(data, instance=instance)
        if not form.is_valid():
            return instance, form
        raw_items = data.get("items", "[]")
        try:
            item_data = json.loads(raw_items)
        except (TypeError, ValueError):
            form.add_error("__all__", "Некоректна конфігурація елементів форми.")
            return instance, form
        if not isinstance(item_data, list):
            form.add_error("__all__", "Некоректна конфігурація елементів форми.")
            return instance, form
        validated_items = []
        seen_fields = set()
        for position, payload in enumerate(item_data, start=1):
            if not isinstance(payload, dict):
                form.add_error("__all__", "Некоректний елемент форми.")
                continue
            field_id = payload.get("field")
            source_type = payload.get("source_type", DocumentFormItem.SOURCE_METADATA)
            source_key = str(payload.get("source_key") or "")
            if source_type == DocumentFormItem.SOURCE_SYSTEM:
                if source_key not in {"number", "date"}:
                    form.add_error("__all__", "Невідоме системне поле форми.")
                    continue
                if source_key in seen_fields:
                    form.add_error("__all__", "Системне поле не може бути додано у форму двічі.")
                    continue
                seen_fields.add(source_key)
                validated_items.append(
                    {
                        "field": None,
                        "item_type": DocumentFormItem.ITEM_FIELD,
                        "source_type": source_type,
                        "source_key": source_key,
                        "title": str(payload.get("title") or ("Номер" if source_key == "number" else "Дата")),
                        "visible": bool(payload.get("visible", True)),
                        "width": int(payload.get("width") or 180),
                        "position": position,
                    }
                )
                continue
            field_form = DocumentFormItemForm(
                {
                    "field": field_id,
                    "title": payload.get("title", ""),
                    "visible": "1" if payload.get("visible", True) else "",
                    "width": payload.get("width", 180),
                },
                document=instance.document,
            )
            if not field_form.is_valid():
                for field_name, errors in field_form.errors.items():
                    for error in errors:
                        form.add_error("__all__", str(error))
                continue
            field = field_form.cleaned_data["field"]
            if field.pk in seen_fields:
                form.add_error("__all__", "Один реквізит не може бути доданий у форму двічі.")
                continue
            seen_fields.add(field.pk)
            validated_items.append(
                {
                    "field": field,
                    "item_type": (
                        DocumentFormItem.ITEM_TABLE_COLUMN
                        if field.section == DocumentFieldMetadata.SECTION_TABLE
                        else DocumentFormItem.ITEM_FIELD
                    ),
                    "source_type": DocumentFormItem.SOURCE_METADATA,
                    "source_key": "",
                    "title": field_form.cleaned_data["title"] or field.synonym or field.identifier,
                    "visible": field_form.cleaned_data["visible"],
                    "width": field_form.cleaned_data["width"],
                    "position": position,
                }
            )
        if not form.is_valid():
            return instance, form
        with transaction.atomic():
            form.save()
            instance.items.all().delete()
            DocumentFormItem.objects.bulk_create(
                [
                    DocumentFormItem(
                        form=instance,
                        field=item["field"],
                        item_type=item["item_type"],
                        source_type=item["source_type"],
                        source_key=item["source_key"],
                        title=item["title"],
                        visible=item["visible"],
                        width=item["width"],
                        position=item["position"],
                    )
                    for item in validated_items
                ]
            )
        return instance, form

    def save_document_form_item(self, data, document, form_instance, instance=None):
        form = DocumentFormItemForm(data, instance=instance, document=document)
        if not form.is_valid():
            return instance, form
        item = form.save(commit=False)
        item.form = form_instance
        if not item.title:
            item.title = item.field_title
        if item.position == 0:
            last_item = (
                form_instance.items.filter(field__section=item.field.section)
                .order_by("-position", "-id")
                .first()
            )
            item.position = (last_item.position if last_item else 0) + 1
        try:
            with transaction.atomic():
                item.save()
        except IntegrityError:
            form.add_error("__all__", "Цей реквізит вже додано до форми документа.")
            return item, form
        return item, form

    def delete_document_form_item(self, item):
        form = item.form
        section = item.field.section if item.field_id else "header"
        item.delete()
        self._normalize_form_positions(form, section)

    def move_document_form_item(self, item, direction):
        if direction not in {"up", "down"}:
            raise ValueError("Неможливо змінити порядок елемента форми.")
        section = item.field.section if item.field_id else "header"
        items = list(
            item.form.items.filter(field__section=section).select_related("field").order_by("position", "id")
        )
        index = next((index for index, current in enumerate(items) if current.pk == item.pk), None)
        if index is None:
            return
        target_index = index - 1 if direction == "up" else index + 1
        if target_index < 0 or target_index >= len(items):
            return
        items[index], items[target_index] = items[target_index], items[index]
        for position, current in enumerate(items, start=1):
            if current.position != position:
                current.position = position
                current.save(update_fields=["position", "updated_at"])

    def _normalize_form_positions(self, form, section):
        items = form.items.filter(field__section=section).order_by("position", "id")
        for position, item in enumerate(items, start=1):
            if item.position != position:
                item.position = position
                item.save(update_fields=["position", "updated_at"])
