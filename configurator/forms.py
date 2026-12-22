import re

from django import forms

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
)


IDENTIFIER_RE = re.compile(r"^[A-Za-zА-Яа-яІіЇїЄєҐґ_][A-Za-zА-Яа-яІіЇїЄєҐґ0-9_]*$")


class ConstantForm(forms.ModelForm):
    class Meta:
        model = Constant
        fields = (
            "identifier",
            "synonym",
            "comment",
            "value_type",
            "length",
            "precision",
            "unlimited",
            "related_directory",
            "related_document",
            "related_enumeration",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["related_directory"].queryset = Directory.objects.order_by("identifier")
        self.fields["related_document"].queryset = DocumentMetadata.objects.order_by("identifier")
        self.fields["related_enumeration"].queryset = MetadataEnumeration.objects.order_by("identifier")
        for field_name in ("related_directory", "related_document", "related_enumeration"):
            self.fields[field_name].required = False

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = Constant.objects.filter(identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Константа з таким ідентифікатором вже існує.")
        return identifier

    def clean(self):
        cleaned_data = super().clean()
        value_type = cleaned_data.get("value_type")
        length = cleaned_data.get("length")
        precision = cleaned_data.get("precision")
        unlimited = cleaned_data.get("unlimited")

        if value_type == Constant.VALUE_TYPE_STRING:
            if not unlimited and (length is None or length <= 0):
                self.add_error("length", "Для рядка потрібно вказати довжину або позначити 'Необмежена'.")
            cleaned_data["precision"] = 0
        elif value_type == Constant.VALUE_TYPE_NUMBER:
            if length is None or length <= 0:
                self.add_error("length", "Для числа потрібно вказати довжину.")
            if precision is None:
                precision = 0
                cleaned_data["precision"] = precision
            elif length is not None and precision > length:
                self.add_error("precision", "Точність не може бути більшою за довжину.")
            cleaned_data["unlimited"] = False
        else:
            cleaned_data["length"] = 0
            cleaned_data["precision"] = 0
            cleaned_data["unlimited"] = False

        if value_type != Constant.VALUE_TYPE_DIRECTORY:
            cleaned_data["related_directory"] = None
        elif not cleaned_data.get("related_directory"):
            self.add_error("related_directory", "Для типу 'Довідник' потрібно вибрати довідник.")
        if value_type != Constant.VALUE_TYPE_DOCUMENT:
            cleaned_data["related_document"] = None
        elif not cleaned_data.get("related_document"):
            self.add_error("related_document", "Для типу 'Документ' потрібно вибрати документ.")
        if value_type != Constant.VALUE_TYPE_ENUM:
            cleaned_data["related_enumeration"] = None
        elif not cleaned_data.get("related_enumeration"):
            self.add_error("related_enumeration", "Для типу 'Перечислення' потрібно вибрати перечислення.")

        return cleaned_data


class DirectoryForm(forms.ModelForm):
    class Meta:
        model = Directory
        fields = (
            "identifier",
            "synonym",
            "comment",
            "parent",
            "levels",
            "code_length",
            "name_length",
            "code_series",
            "code_type",
            "main_presentation",
            "groups_on_top",
            "auto_numbering",
            "unique_control",
            "shared_item_group_form",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = Directory.objects.all()
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = queryset
        self.fields["parent"].required = False

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = Directory.objects.filter(identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Довідник з таким ідентифікатором вже існує.")
        return identifier

    def clean(self):
        cleaned_data = super().clean()
        parent = cleaned_data.get("parent")
        if self.instance.pk and parent:
            if parent.pk == self.instance.pk:
                self.add_error("parent", "Довідник не може бути підпорядкований самому собі.")
            ancestor = parent
            while ancestor:
                if ancestor.pk == self.instance.pk:
                    self.add_error("parent", "Циклічне підпорядкування довідників не допускається.")
                    break
                ancestor = ancestor.parent

        for field_name, message in (
            ("levels", "Кількість рівнів має бути не меншою за 1."),
            ("code_length", "Довжина коду має бути додатним числом."),
            ("name_length", "Довжина найменування має бути додатним числом."),
        ):
            value = cleaned_data.get(field_name)
            if value is None or value <= 0:
                self.add_error(field_name, message)

        return cleaned_data


class DirectoryAttributeForm(forms.ModelForm):
    class Meta:
        model = DirectoryAttribute
        fields = (
            "identifier",
            "synonym",
            "comment",
            "value_type",
            "length",
            "precision",
            "unlimited",
            "related_directory",
            "related_enumeration",
        )

    def __init__(self, *args, directory=None, **kwargs):
        self.directory = directory
        super().__init__(*args, **kwargs)
        self.fields["related_directory"].queryset = Directory.objects.order_by("identifier")
        self.fields["related_directory"].required = False
        self.fields["related_enumeration"].queryset = MetadataEnumeration.objects.order_by("identifier")
        self.fields["related_enumeration"].required = False
        self.fields["length"].required = False
        self.fields["precision"].required = False

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = DirectoryAttribute.objects.filter(directory=self.directory, identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Реквізит з таким ідентифікатором вже існує в цьому довіднику.")
        return identifier

    def clean(self):
        cleaned_data = super().clean()
        value_type = cleaned_data.get("value_type")
        length = cleaned_data.get("length")
        precision = cleaned_data.get("precision")
        unlimited = cleaned_data.get("unlimited")
        related_directory = cleaned_data.get("related_directory")
        related_enumeration = cleaned_data.get("related_enumeration")

        if value_type == Constant.VALUE_TYPE_STRING:
            if not unlimited and (length is None or length <= 0):
                self.add_error("length", "Для рядка потрібно вказати додатну довжину або позначити 'Необмежена'.")
            cleaned_data["precision"] = 0
            cleaned_data["related_directory"] = None
        elif value_type == Constant.VALUE_TYPE_NUMBER:
            if length is None or length <= 0:
                self.add_error("length", "Для числа потрібно вказати додатну довжину.")
            if precision is None:
                precision = 0
                cleaned_data["precision"] = precision
            elif precision < 0:
                self.add_error("precision", "Для числа потрібно вказати точність не меншу за 0.")
            elif length is not None and precision > length:
                self.add_error("precision", "Точність не може бути більшою за довжину.")
            cleaned_data["unlimited"] = False
            cleaned_data["related_directory"] = None
        elif value_type == Constant.VALUE_TYPE_DIRECTORY:
            if related_directory is None:
                self.add_error("related_directory", "Для типу 'Довідник' потрібно вибрати конкретний довідник.")
            cleaned_data["length"] = 0
            cleaned_data["precision"] = 0
            cleaned_data["unlimited"] = False
            cleaned_data["related_enumeration"] = None
        elif value_type == Constant.VALUE_TYPE_ENUM:
            if related_enumeration is None:
                self.add_error("related_enumeration", "Для типу 'Перечислення' потрібно вибрати перечислення.")
            cleaned_data["length"] = 0
            cleaned_data["precision"] = 0
            cleaned_data["unlimited"] = False
            cleaned_data["related_directory"] = None
        else:
            cleaned_data["length"] = 0
            cleaned_data["precision"] = 0
            cleaned_data["unlimited"] = False
            cleaned_data["related_directory"] = None
            cleaned_data["related_enumeration"] = None

        return cleaned_data


class MetadataEnumerationForm(forms.ModelForm):
    class Meta:
        model = MetadataEnumeration
        fields = ("identifier", "synonym", "comment", "description")

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = MetadataEnumeration.objects.filter(identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Перечислення з таким ідентифікатором вже існує.")
        return identifier


class MetadataEnumerationValueForm(forms.ModelForm):
    class Meta:
        model = MetadataEnumerationValue
        fields = ("identifier", "comment", "synonym", "is_active")

    def __init__(self, *args, enumeration=None, **kwargs):
        self.enumeration = enumeration
        super().__init__(*args, **kwargs)
        self.fields["synonym"].required = True

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = MetadataEnumerationValue.objects.filter(enumeration=self.enumeration, identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Значення з таким ідентифікатором вже існує в цьому перечисленні.")
        return identifier

    def clean_synonym(self):
        synonym = (self.cleaned_data.get("synonym") or "").strip()
        if not synonym:
            raise forms.ValidationError("Подання обов'язкове.")
        return synonym


class DirectoryElementFormMetadataForm(forms.ModelForm):
    class Meta:
        model = DirectoryElementFormMetadata
        fields = ("title", "columns")

    def clean_columns(self):
        columns = self.cleaned_data.get("columns")
        if columns is None or columns < 1 or columns > 3:
            raise forms.ValidationError("Кількість колонок має бути від 1 до 3.")
        return columns


class DirectoryElementFormItemForm(forms.ModelForm):
    class Meta:
        model = DirectoryElementFormItem
        fields = (
            "field_kind",
            "system_field",
            "attribute",
            "label",
            "control_type",
            "required",
            "visible",
            "read_only",
            "width",
            "position_y",
        )

    def __init__(self, *args, directory=None, **kwargs):
        self.directory = directory
        super().__init__(*args, **kwargs)
        self.fields["attribute"].queryset = DirectoryAttribute.objects.filter(directory=directory).order_by("position", "id")
        self.fields["attribute"].required = False
        self.fields["system_field"].required = False
        self.fields["label"].required = False
        self.fields["position_y"].required = False

    def clean(self):
        cleaned_data = super().clean()
        field_kind = cleaned_data.get("field_kind")
        system_field = cleaned_data.get("system_field")
        attribute = cleaned_data.get("attribute")

        if field_kind == DirectoryElementFormItem.FIELD_KIND_SYSTEM:
            if not system_field:
                self.add_error("system_field", "Виберіть стандартне поле.")
            cleaned_data["attribute"] = None
        elif field_kind == DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE:
            if attribute is None:
                self.add_error("attribute", "Виберіть реквізит.")
            elif self.directory and attribute.directory_id != self.directory.pk:
                self.add_error("attribute", "Реквізит належить іншому довіднику.")
            cleaned_data["system_field"] = ""
        else:
            self.add_error("field_kind", "Виберіть вид поля.")

        return cleaned_data


class DocumentMetadataForm(forms.ModelForm):
    class Meta:
        model = DocumentMetadata
        fields = (
            "identifier",
            "synonym",
            "comment",
            "journal",
            "numerator",
            "periodicity",
            "number_type",
            "number_length",
            "auto_numbering",
            "unique_control",
            "allow_posting",
            "auto_delete_movements",
            "auto_row_numbering",
            "accounting",
            "calculation_accounting",
            "operational_accounting",
        )

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = DocumentMetadata.objects.filter(identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Документ з таким ідентифікатором вже існує.")
        return identifier

    def clean_number_length(self):
        number_length = self.cleaned_data.get("number_length")
        if number_length is None or number_length <= 0:
            raise forms.ValidationError("Довжина номера має бути додатним числом.")
        return number_length


class DocumentFieldMetadataForm(forms.ModelForm):
    class Meta:
        model = DocumentFieldMetadata
        fields = (
            "section",
            "identifier",
            "synonym",
            "data_type",
            "length",
            "precision",
            "required",
            "default_value",
            "related_directory",
            "related_document",
            "related_enumeration",
        )

    def __init__(self, *args, document=None, **kwargs):
        self.document = document
        super().__init__(*args, **kwargs)
        self.fields["length"].required = False
        self.fields["precision"].required = False
        self.fields["related_directory"].queryset = Directory.objects.order_by("identifier")
        self.fields["related_directory"].required = False
        self.fields["related_enumeration"].queryset = MetadataEnumeration.objects.order_by("identifier")
        self.fields["related_enumeration"].required = False
        document_queryset = DocumentMetadata.objects.order_by("identifier")
        if document and document.pk:
            document_queryset = document_queryset.exclude(pk=document.pk)
        self.fields["related_document"].queryset = document_queryset
        self.fields["related_document"].required = False

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        section = self.data.get("section") or self.initial.get("section") or getattr(self.instance, "section", "")
        queryset = DocumentFieldMetadata.objects.filter(
            document=self.document,
            section=section,
            identifier__iexact=identifier,
        )
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Реквізит з таким ідентифікатором вже існує в цьому розділі документа.")
        return identifier

    def clean(self):
        cleaned_data = super().clean()
        data_type = cleaned_data.get("data_type")
        length = cleaned_data.get("length")
        precision = cleaned_data.get("precision")
        related_directory = cleaned_data.get("related_directory")
        related_document = cleaned_data.get("related_document")
        related_enumeration = cleaned_data.get("related_enumeration")

        if data_type in {DocumentFieldMetadata.TYPE_STRING, DocumentFieldMetadata.TYPE_NUMBER}:
            if length is None or length <= 0:
                self.add_error("length", "Для цього типу потрібно вказати додатну довжину.")
        else:
            cleaned_data["length"] = 0

        if data_type == DocumentFieldMetadata.TYPE_NUMBER:
            if precision is None:
                precision = 0
                cleaned_data["precision"] = precision
            elif precision < 0:
                self.add_error("precision", "Точність має бути не меншою за 0.")
            elif length is not None and precision > length:
                self.add_error("precision", "Точність не може бути більшою за довжину.")
        else:
            cleaned_data["precision"] = 0

        if data_type == DocumentFieldMetadata.TYPE_DIRECTORY:
            if related_directory is None:
                self.add_error("related_directory", "Для типу 'Довідник' потрібно вибрати довідник.")
            cleaned_data["related_document"] = None
            cleaned_data["related_enumeration"] = None
        elif data_type == DocumentFieldMetadata.TYPE_DOCUMENT:
            if related_document is None:
                self.add_error("related_document", "Для типу 'Документ' потрібно вибрати документ.")
            cleaned_data["related_directory"] = None
            cleaned_data["related_enumeration"] = None
        elif data_type == DocumentFieldMetadata.TYPE_ENUM:
            if related_enumeration is None:
                self.add_error("related_enumeration", "Для типу 'Перечислення' потрібно вибрати перечислення.")
            cleaned_data["related_directory"] = None
            cleaned_data["related_document"] = None
        else:
            cleaned_data["related_directory"] = None
            cleaned_data["related_document"] = None
            cleaned_data["related_enumeration"] = None

        return cleaned_data


class DocumentFormMetadataForm(forms.ModelForm):
    class Meta:
        model = DocumentFormMetadata
        fields = ("title", "columns")

    def clean_columns(self):
        columns = self.cleaned_data.get("columns")
        if columns is None or columns < 1 or columns > 4:
            raise forms.ValidationError("Кількість колонок має бути від 1 до 4.")
        return columns


class DocumentFormItemForm(forms.ModelForm):
    class Meta:
        model = DocumentFormItem
        fields = ("field", "title", "visible", "width")

    def __init__(self, *args, document=None, **kwargs):
        self.document = document
        super().__init__(*args, **kwargs)
        self.fields["field"].queryset = (
            DocumentFieldMetadata.objects.filter(document=document)
            .order_by("section", "position", "id")
            if document
            else DocumentFieldMetadata.objects.none()
        )
        self.fields["title"].required = False

    def clean_field(self):
        field = self.cleaned_data.get("field")
        if field is None:
            raise forms.ValidationError("Виберіть реквізит документа.")
        if self.document and field.document_id != self.document.pk:
            raise forms.ValidationError("Реквізит належить іншому документу.")
        return field

    def clean_title(self):
        return (self.cleaned_data.get("title") or "").strip()

    def clean_width(self):
        width = self.cleaned_data.get("width")
        if width is None or width < 40 or width > 1000:
            raise forms.ValidationError("Ширина має бути від 40 до 1000 пікселів.")
        return width


class MetadataJournalForm(forms.ModelForm):
    class Meta:
        model = MetadataJournal
        fields = ("identifier", "synonym", "comment", "journal_type", "description")

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = MetadataJournal.objects.filter(identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Журнал з таким ідентифікатором вже існує.")
        return identifier


class MetadataJournalColumnForm(forms.ModelForm):
    class Meta:
        model = MetadataJournalColumn
        fields = (
            "identifier",
            "title",
            "source_type",
            "source_field",
            "document_field",
            "expression",
            "width",
            "is_visible",
        )

    def __init__(self, *args, journal=None, **kwargs):
        self.journal = journal
        super().__init__(*args, **kwargs)
        if journal and journal.pk:
            document_ids = journal.documents.values_list("document_type_id", flat=True)
            self.fields["document_field"].queryset = DocumentFieldMetadata.objects.filter(document_id__in=document_ids).order_by(
                "document__identifier",
                "section",
                "position",
                "id",
            )
        else:
            self.fields["document_field"].queryset = DocumentFieldMetadata.objects.none()
        self.fields["document_field"].required = False
        self.fields["source_field"].required = False
        self.fields["expression"].required = False

    def clean_identifier(self):
        identifier = (self.cleaned_data.get("identifier") or "").strip()
        if not identifier:
            raise forms.ValidationError("Ідентифікатор обов'язковий.")
        if " " in identifier:
            raise forms.ValidationError("Ідентифікатор не може містити пробіли.")
        if not IDENTIFIER_RE.match(identifier):
            raise forms.ValidationError("Ідентифікатор має починатися з літери або '_' і містити тільки літери, цифри та '_'.")
        queryset = MetadataJournalColumn.objects.filter(journal=self.journal, identifier__iexact=identifier)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("Графа з таким ідентифікатором вже існує в цьому журналі.")
        return identifier

    def clean_width(self):
        width = self.cleaned_data.get("width")
        if width is None or width <= 0:
            raise forms.ValidationError("Ширина має бути додатним числом.")
        return width

    def clean(self):
        cleaned_data = super().clean()
        source_type = cleaned_data.get("source_type")
        source_field = (cleaned_data.get("source_field") or "").strip()
        document_field = cleaned_data.get("document_field")
        expression = (cleaned_data.get("expression") or "").strip()

        if source_type == MetadataJournalColumn.SOURCE_SYSTEM:
            if not source_field:
                self.add_error("source_field", "Для системної графи потрібно вказати поле джерела.")
            cleaned_data["document_field"] = None
            cleaned_data["expression"] = ""
        elif source_type == MetadataJournalColumn.SOURCE_DOCUMENT_FIELD:
            if document_field is None:
                self.add_error("document_field", "Для графи з реквізиту потрібно вибрати реквізит документа.")
            else:
                cleaned_data["source_field"] = document_field.identifier
            cleaned_data["expression"] = ""
        elif source_type == MetadataJournalColumn.SOURCE_EXPRESSION:
            if not expression:
                self.add_error("expression", "Для графи-виразу потрібно вказати вираз.")
            cleaned_data["document_field"] = None

        return cleaned_data
