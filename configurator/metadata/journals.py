from django.db import transaction

from configurator.forms import MetadataJournalColumnForm, MetadataJournalForm
from configurator.metadata.base import BaseObjectModule
from configurator.models import DocumentMetadata, MetadataJournal, MetadataJournalColumn, MetadataJournalDocument


class MetadataJournalModule(BaseObjectModule):
    def form(self, data=None, instance=None):
        return self.on_form_open(MetadataJournalForm(data, instance=instance))

    def column_form(self, data=None, instance=None, journal=None):
        return MetadataJournalColumnForm(data, instance=instance, journal=journal)

    def save(self, data, instance=None):
        form = self.form(data, instance)
        self.before_validate(form)
        if not form.is_valid():
            return None, form
        self.after_validate(form)
        journal = form.save(commit=False)
        journal = self.before_save(form, journal)
        if not journal.forms_metadata:
            journal.forms_metadata = {
                "journal_list": "standard",
                "selection_form": None,
            }
        if not journal.module_metadata:
            journal.module_metadata = {"module": None}
        journal.save()
        self.after_save(journal)
        return journal, form

    def copy(self, source):
        with transaction.atomic():
            journal = MetadataJournal.objects.create(
                identifier=self._next_copy_identifier(source.identifier),
                synonym=f"{source.synonym or source.identifier} (копія)",
                comment=source.comment,
                journal_type=source.journal_type,
                description=source.description,
                forms_metadata=source.forms_metadata,
                module_metadata=source.module_metadata,
            )
            for item in source.documents.order_by("sort_order", "id"):
                MetadataJournalDocument.objects.create(
                    journal=journal,
                    document_type=item.document_type,
                    sort_order=item.sort_order,
                )
            for column in source.columns.order_by("sort_order", "id"):
                MetadataJournalColumn.objects.create(
                    journal=journal,
                    identifier=column.identifier,
                    title=column.title,
                    source_type=column.source_type,
                    source_field=column.source_field,
                    document_field=column.document_field,
                    expression=column.expression,
                    width=column.width,
                    sort_order=column.sort_order,
                    is_visible=column.is_visible,
                )
        return journal

    def delete(self, journal):
        self.before_delete(journal)
        journal.delete()
        self.after_delete(journal)

    def add_document(self, journal, document_type):
        if MetadataJournalDocument.objects.filter(journal=journal, document_type=document_type).exists():
            return None
        last_item = journal.documents.order_by("-sort_order", "-id").first()
        return MetadataJournalDocument.objects.create(
            journal=journal,
            document_type=document_type,
            sort_order=(last_item.sort_order if last_item else 0) + 1,
        )

    def remove_document(self, item):
        journal = item.journal
        item.delete()
        self._normalize_documents(journal)

    def move_document(self, item, direction):
        items = list(item.journal.documents.order_by("sort_order", "id"))
        self._move_ordered_item(items, item.pk, direction, "sort_order")

    def save_column(self, data, journal, instance=None):
        form = self.column_form(data, instance=instance, journal=journal)
        if not form.is_valid():
            return None, form
        column = form.save(commit=False)
        column.journal = journal
        if column.sort_order == 0:
            last_column = journal.columns.order_by("-sort_order", "-id").first()
            column.sort_order = (last_column.sort_order if last_column else 0) + 1
        column.save()
        return column, form

    def delete_column(self, column):
        journal = column.journal
        column.delete()
        self._normalize_columns(journal)

    def move_column(self, column, direction):
        columns = list(column.journal.columns.order_by("sort_order", "id"))
        self._move_ordered_item(columns, column.pk, direction, "sort_order")

    def _normalize_documents(self, journal):
        for sort_order, item in enumerate(journal.documents.order_by("sort_order", "id"), start=1):
            if item.sort_order != sort_order:
                item.sort_order = sort_order
                item.save(update_fields=["sort_order"])

    def _normalize_columns(self, journal):
        for sort_order, column in enumerate(journal.columns.order_by("sort_order", "id"), start=1):
            if column.sort_order != sort_order:
                column.sort_order = sort_order
                column.save(update_fields=["sort_order"])

    def _move_ordered_item(self, items, item_id, direction, order_field):
        index = next((i for i, item in enumerate(items) if item.pk == item_id), None)
        if index is None:
            return
        target_index = index - 1 if direction == "up" else index + 1
        if target_index < 0 or target_index >= len(items):
            return
        items[index], items[target_index] = items[target_index], items[index]
        for sort_order, item in enumerate(items, start=1):
            if getattr(item, order_field) != sort_order:
                setattr(item, order_field, sort_order)
                item.save(update_fields=[order_field])

    def _next_copy_identifier(self, identifier):
        index = 1
        while MetadataJournal.objects.filter(identifier__iexact=f"{identifier}Копія{index}").exists():
            index += 1
        return f"{identifier}Копія{index}"


def available_document_types():
    return DocumentMetadata.objects.order_by("identifier")
