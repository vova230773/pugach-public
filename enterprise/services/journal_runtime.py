from dataclasses import dataclass
from datetime import datetime, time

from django.core.paginator import Paginator
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from configurator.models import DocumentInstance, MetadataJournal, MetadataJournalColumn
from enterprise.services.document_registry import document_registry


@dataclass(frozen=True)
class JournalRow:
    object_id: int
    document_identifier: str
    document_name: str
    date: object
    number: str
    object: DocumentInstance
    values: dict
    edit_url: str


class JournalRuntimeService:
    def __init__(self, journal_identifier, user, params=None):
        self.journal = MetadataJournal.objects.prefetch_related(
            "documents__document_type",
            "columns__document_field",
        ).get(identifier=journal_identifier)
        self.user = user
        self.params = params or {}

    def context(self):
        columns = list(self.journal.columns.filter(is_visible=True).order_by("sort_order", "id"))
        document_types = self._visible_document_types()
        rows = self._rows(document_types, columns)
        rows = self._sort_rows(rows)
        paginator = Paginator(rows, 25)
        page_obj = paginator.get_page(self.params.get("page") or 1)
        return {
            "journal": self.journal,
            "columns": columns,
            "rows": page_obj.object_list,
            "page_obj": page_obj,
            "document_types": document_types,
            "creatable_document_types": [doc for doc in document_types if document_registry.user_can_create(self.user, doc)],
            "filters": self._filters(),
        }

    def journals_menu(self):
        return MetadataJournal.objects.order_by("identifier")

    def _visible_document_types(self):
        selected_type = self.params.get("document_type") or ""
        queryset = self.journal.documents.select_related("document_type").order_by("sort_order", "id")
        document_types = [item.document_type for item in queryset]
        document_types = [doc for doc in document_types if document_registry.user_can_view(self.user, doc)]
        if selected_type:
            document_types = [doc for doc in document_types if doc.identifier == selected_type]
        return document_types

    def _rows(self, document_types, columns):
        if not document_types:
            return []
        queryset = DocumentInstance.objects.select_related("metadata").filter(metadata__in=document_types)
        queryset = self._apply_period(queryset)
        search = (self.params.get("q") or "").strip()
        if search:
            queryset = queryset.filter(Q(number__icontains=search) | Q(metadata__identifier__icontains=search) | Q(metadata__synonym__icontains=search))
        rows = []
        for instance in queryset.order_by("-date", "-id")[:500]:
            entry = document_registry.entry_for(instance.metadata)
            rows.append(
                JournalRow(
                    object_id=instance.pk,
                    document_identifier=instance.metadata.identifier,
                    document_name=instance.metadata.synonym or instance.metadata.identifier,
                    date=instance.date,
                    number=instance.number,
                    object=instance,
                    values={column.identifier: self._column_value(instance, column) for column in columns},
                    edit_url=entry.edit_url(instance.pk),
                )
            )
        return rows

    def _apply_period(self, queryset):
        date_from = self._parse_date(self.params.get("date_from"))
        date_to = self._parse_date(self.params.get("date_to"))
        quick_period = self.params.get("period")
        if quick_period and not date_from and not date_to:
            date_from, date_to = self._quick_period(quick_period)
        if date_from:
            queryset = queryset.filter(date__gte=timezone.make_aware(datetime.combine(date_from, time.min)))
        if date_to:
            queryset = queryset.filter(date__lte=timezone.make_aware(datetime.combine(date_to, time.max)))
        return queryset

    def _sort_rows(self, rows):
        sort = self.params.get("sort") or "date"
        reverse_sort = (self.params.get("direction") or "desc") != "asc"
        if sort == "number":
            return sorted(rows, key=lambda row: row.number or "", reverse=reverse_sort)
        if sort in {"document", "document_name"}:
            return sorted(rows, key=lambda row: row.document_name or "", reverse=reverse_sort)
        return sorted(rows, key=lambda row: (row.date is not None, row.date, row.object_id), reverse=reverse_sort)

    def _column_value(self, instance, column):
        if column.source_type == MetadataJournalColumn.SOURCE_SYSTEM:
            return self._system_value(instance, column.source_field)
        if column.source_type == MetadataJournalColumn.SOURCE_DOCUMENT_FIELD:
            field_name = column.source_field or (column.document_field.identifier if column.document_field else "")
            return instance.header_values.get(field_name, "")
        if column.source_type == MetadataJournalColumn.SOURCE_EXPRESSION:
            return ""
        return ""

    def _system_value(self, instance, field_name):
        if field_name == "date":
            return instance.date
        if field_name == "number":
            return instance.number
        if field_name == "document":
            return instance.metadata.synonym or instance.metadata.identifier
        if field_name == "author":
            return ""
        if field_name == "state":
            return "Проведений" if instance.posted else "Не проведений"
        if field_name == "posted":
            return "Так" if instance.posted else "Ні"
        return ""

    def _filters(self):
        return {
            "date_from": self.params.get("date_from", ""),
            "date_to": self.params.get("date_to", ""),
            "period": self.params.get("period", ""),
            "document_type": self.params.get("document_type", ""),
            "q": self.params.get("q", ""),
            "sort": self.params.get("sort", "date"),
            "direction": self.params.get("direction", "desc"),
        }

    def _parse_date(self, value):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None

    def _quick_period(self, period):
        today = timezone.localdate()
        if period == "today":
            return today, today
        if period == "month":
            return today.replace(day=1), today
        if period == "quarter":
            month = ((today.month - 1) // 3) * 3 + 1
            return today.replace(month=month, day=1), today
        if period == "year":
            return today.replace(month=1, day=1), today
        return None, None


def journals_menu():
    return MetadataJournal.objects.order_by("identifier")


def runtime_journal_url(journal):
    return reverse("enterprise:journal_runtime", kwargs={"journal_identifier": journal.identifier})
