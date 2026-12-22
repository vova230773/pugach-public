from django.db import transaction
from django.forms import ValidationError

from configurator.forms import MetadataEnumerationForm, MetadataEnumerationValueForm
from configurator.metadata.base import BaseObjectModule
from configurator.models import (
    DirectoryAttribute,
    DocumentFieldMetadata,
    DocumentInstance,
    DocumentRow,
    MetadataEnumerationValue,
)


class MetadataEnumerationModule(BaseObjectModule):
    def form(self, data=None, instance=None):
        return self.on_form_open(MetadataEnumerationForm(data, instance=instance))

    def value_form(self, data=None, instance=None, enumeration=None):
        return MetadataEnumerationValueForm(data, instance=instance, enumeration=enumeration)

    def save(self, data, instance=None):
        form = self.form(data, instance)
        self.before_validate(form)
        if not form.is_valid():
            return None, form
        self.after_validate(form)
        enumeration = form.save(commit=False)
        enumeration = self.before_save(form, enumeration)
        enumeration.save()
        self.after_save(enumeration)
        return enumeration, form

    def delete(self, enumeration):
        dependencies = self.delete_dependencies(enumeration)
        if dependencies:
            return dependencies
        self.before_delete(enumeration)
        enumeration.delete()
        self.after_delete(enumeration)
        return []

    def save_value(self, data, enumeration, instance=None):
        form = self.value_form(data, instance=instance, enumeration=enumeration)
        if not form.is_valid():
            return None, form
        value = form.save(commit=False)
        value.enumeration = enumeration
        if value.sort_order == 0:
            last_value = enumeration.values.order_by("-sort_order", "-id").first()
            value.sort_order = (last_value.sort_order if last_value else 0) + 1
        value.save()
        return value, form

    def delete_value(self, value):
        if self.value_used_in_data(value):
            return ["Значення використовується в даних і не може бути видалене."]
        enumeration = value.enumeration
        value.delete()
        self.normalize_positions(enumeration)
        return []

    def move_value(self, value, direction):
        values = list(value.enumeration.values.order_by("sort_order", "id"))
        index = next((i for i, item in enumerate(values) if item.pk == value.pk), None)
        if index is None or direction not in {"up", "down"}:
            raise ValidationError("Неможливо змінити порядок значення.")
        target_index = index - 1 if direction == "up" else index + 1
        if target_index < 0 or target_index >= len(values):
            return
        values[index], values[target_index] = values[target_index], values[index]
        self._save_positions(values)

    def sort_values_by_presentation(self, enumeration):
        values = sorted(
            enumeration.values.all(),
            key=lambda value: ((value.synonym or value.identifier).casefold(), value.identifier.casefold()),
        )
        self._save_positions(values)

    def delete_dependencies(self, enumeration):
        dependencies = []
        if DirectoryAttribute.objects.filter(related_enumeration=enumeration).exists():
            dependencies.append("Перечислення використовується реквізитами об'єктів метаданих і не може бути видалене.")
        if DocumentFieldMetadata.objects.filter(related_enumeration=enumeration).exists():
            dependencies.append("Перечислення використовується реквізитами об'єктів метаданих і не може бути видалене.")
        if self.enumeration_used_in_data(enumeration):
            dependencies.append("У бізнес-даних уже є значення цього перечислення.")
        return dependencies

    def enumeration_used_in_data(self, enumeration):
        return any(self.value_used_in_data(value) for value in enumeration.values.all())

    def value_used_in_data(self, value):
        keys = {str(value.pk), value.identifier}
        header_fields = DocumentFieldMetadata.objects.filter(
            data_type=DocumentFieldMetadata.TYPE_ENUM,
            related_enumeration=value.enumeration,
            section=DocumentFieldMetadata.SECTION_HEADER,
        )
        for field in header_fields:
            if DocumentInstance.objects.filter(metadata=field.document).exists():
                for instance in DocumentInstance.objects.filter(metadata=field.document).only("header_values"):
                    if str(instance.header_values.get(field.identifier, "")) in keys:
                        return True

        table_fields = DocumentFieldMetadata.objects.filter(
            data_type=DocumentFieldMetadata.TYPE_ENUM,
            related_enumeration=value.enumeration,
            section=DocumentFieldMetadata.SECTION_TABLE,
        )
        for field in table_fields:
            rows = DocumentRow.objects.filter(instance__metadata=field.document).only("values")
            for row in rows:
                if str(row.values.get(field.identifier, "")) in keys:
                    return True
        return False

    def normalize_positions(self, enumeration):
        self._save_positions(enumeration.values.order_by("sort_order", "id"))

    @transaction.atomic
    def _save_positions(self, values):
        for sort_order, value in enumerate(values, start=1):
            if value.sort_order != sort_order:
                value.sort_order = sort_order
                value.save(update_fields=["sort_order"])
