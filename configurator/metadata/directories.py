from django.db import IntegrityError, transaction
from django.forms import ValidationError

from configurator.forms import DirectoryElementFormItemForm, DirectoryElementFormMetadataForm
from configurator.metadata.base import BaseObjectModule
from configurator.models import Constant, DirectoryElementFormItem, DirectoryElementFormMetadata


class DirectoryMetadataModule(BaseObjectModule):
    REMOVED_ATTRIBUTE_KEY = "element_form_removed_attributes"

    def get_or_create_element_form(self, directory):
        form, created = DirectoryElementFormMetadata.objects.get_or_create(
            directory=directory,
            defaults={
                "title": directory.synonym or directory.identifier,
                "columns": 1,
            },
        )
        if created:
            self.ensure_default_element_items(form)
        else:
            self.ensure_attribute_items(form)
        return form

    @transaction.atomic
    def ensure_default_element_items(self, form):
        self._create_item(
            form,
            field_kind=DirectoryElementFormItem.FIELD_KIND_SYSTEM,
            system_field=DirectoryElementFormItem.SYSTEM_FIELD_CODE,
            label="Код",
            control_type=DirectoryElementFormItem.CONTROL_INPUT,
            required=True,
        )
        self._create_item(
            form,
            field_kind=DirectoryElementFormItem.FIELD_KIND_SYSTEM,
            system_field=DirectoryElementFormItem.SYSTEM_FIELD_NAME,
            label="Найменування",
            control_type=DirectoryElementFormItem.CONTROL_INPUT,
            required=True,
            width=DirectoryElementFormItem.WIDTH_FULL,
        )
        self.ensure_attribute_items(form)

    def ensure_attribute_items(self, form):
        existing_attribute_ids = set(
            form.items.filter(field_kind=DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE).values_list("attribute_id", flat=True)
        )
        removed_attribute_ids = self.removed_attribute_ids(form.directory)
        for attribute in form.directory.requisites.order_by("position", "id"):
            if attribute.pk not in existing_attribute_ids and attribute.pk not in removed_attribute_ids:
                self._create_item(
                    form,
                    field_kind=DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE,
                    attribute=attribute,
                    label=attribute.synonym or attribute.identifier,
                    control_type=self.control_type_for_attribute(attribute),
                )

    def save_element_form(self, data, instance):
        form = DirectoryElementFormMetadataForm(data, instance=instance)
        if form.is_valid():
            form.save()
        return instance, form

    def save_element_form_item(self, data, element_form, instance=None):
        form = DirectoryElementFormItemForm(data, instance=instance, directory=element_form.directory)
        if not form.is_valid():
            return instance, form

        item = form.save(commit=False)
        item.form = element_form
        if not item.label:
            item.label = item.field_title
        if item.position == 0:
            last_item = element_form.items.order_by("-position", "-id").first()
            item.position = (last_item.position if last_item else 0) + 1
        if item.position_y == 0:
            item.position_y = item.position
        try:
            item.save()
        except IntegrityError:
            form.add_error("__all__", "Це поле вже додано до форми елемента.")
            return item, form
        if item.field_kind == DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE and item.attribute_id:
            self.unmark_attribute_removed(element_form.directory, item.attribute_id)
        return item, form

    def delete_element_form_item(self, item):
        element_form = item.form
        if item.field_kind == DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE and item.attribute_id:
            self.mark_attribute_removed(element_form.directory, item.attribute_id)
        item.delete()
        self.normalize_positions(element_form)

    def move_element_form_item(self, item, direction):
        items = list(item.form.items.order_by("position", "id"))
        index = next((i for i, current in enumerate(items) if current.pk == item.pk), None)
        if index is None or direction not in {"up", "down"}:
            raise ValidationError("Неможливо змінити порядок елемента форми.")
        target_index = index - 1 if direction == "up" else index + 1
        if target_index < 0 or target_index >= len(items):
            return
        items[index], items[target_index] = items[target_index], items[index]
        self._save_positions(items)

    def normalize_positions(self, element_form):
        self._save_positions(element_form.items.order_by("position", "id"))

    def control_type_for_attribute(self, attribute):
        if attribute.value_type == Constant.VALUE_TYPE_NUMBER:
            return DirectoryElementFormItem.CONTROL_NUMBER
        if attribute.value_type == Constant.VALUE_TYPE_DATE:
            return DirectoryElementFormItem.CONTROL_DATE
        if attribute.value_type == Constant.VALUE_TYPE_BOOLEAN:
            return DirectoryElementFormItem.CONTROL_CHECKBOX
        if attribute.value_type == Constant.VALUE_TYPE_DIRECTORY:
            return DirectoryElementFormItem.CONTROL_DIRECTORY_SELECT
        if attribute.value_type == Constant.VALUE_TYPE_ENUM:
            return DirectoryElementFormItem.CONTROL_SELECT
        if attribute.unlimited:
            return DirectoryElementFormItem.CONTROL_TEXTAREA
        return DirectoryElementFormItem.CONTROL_INPUT

    def _create_item(self, form, **kwargs):
        last_item = form.items.order_by("-position", "-id").first()
        defaults = {
            "position": (last_item.position if last_item else 0) + 1,
            "visible": True,
            "read_only": False,
            "width": DirectoryElementFormItem.WIDTH_AUTO,
        }
        defaults["position_y"] = defaults["position"]
        defaults.update(kwargs)
        return DirectoryElementFormItem.objects.create(form=form, **defaults)

    def removed_attribute_ids(self, directory):
        metadata = directory.forms_metadata or {}
        return {int(attribute_id) for attribute_id in metadata.get(self.REMOVED_ATTRIBUTE_KEY, []) if str(attribute_id).isdigit()}

    def mark_attribute_removed(self, directory, attribute_id):
        metadata = directory.forms_metadata or {}
        removed = self.removed_attribute_ids(directory)
        removed.add(int(attribute_id))
        metadata[self.REMOVED_ATTRIBUTE_KEY] = sorted(removed)
        directory.forms_metadata = metadata
        directory.save(update_fields=["forms_metadata"])

    def unmark_attribute_removed(self, directory, attribute_id):
        metadata = directory.forms_metadata or {}
        removed = self.removed_attribute_ids(directory)
        removed.discard(int(attribute_id))
        metadata[self.REMOVED_ATTRIBUTE_KEY] = sorted(removed)
        directory.forms_metadata = metadata
        directory.save(update_fields=["forms_metadata"])

    def _save_positions(self, items):
        for position, current in enumerate(items, start=1):
            if current.position != position:
                current.position = position
                current.save(update_fields=["position"])
