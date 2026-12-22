from django.db import models


class Constant(models.Model):
    VALUE_TYPE_STRING = "string"
    VALUE_TYPE_NUMBER = "number"
    VALUE_TYPE_DATE = "date"
    VALUE_TYPE_BOOLEAN = "boolean"
    VALUE_TYPE_DIRECTORY = "directory"
    VALUE_TYPE_ENUM = "enum"
    VALUE_TYPE_DOCUMENT = "document"

    VALUE_TYPE_CHOICES = (
        (VALUE_TYPE_STRING, "Рядок"),
        (VALUE_TYPE_NUMBER, "Число"),
        (VALUE_TYPE_DATE, "Дата"),
        (VALUE_TYPE_BOOLEAN, "Булево"),
        (VALUE_TYPE_DIRECTORY, "Довідник"),
        (VALUE_TYPE_DOCUMENT, "Документ"),
        (VALUE_TYPE_ENUM, "Перечислення"),
    )

    identifier = models.CharField(max_length=100, unique=True, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    value_type = models.CharField(
        max_length=20,
        choices=VALUE_TYPE_CHOICES,
        default=VALUE_TYPE_STRING,
        verbose_name="Тип значення",
    )
    length = models.PositiveIntegerField(default=10, verbose_name="Довжина")
    precision = models.PositiveIntegerField(default=0, verbose_name="Точність")
    unlimited = models.BooleanField(default=False, verbose_name="Необмежена")
    related_directory = models.ForeignKey(
        "Directory",
        on_delete=models.PROTECT,
        related_name="referenced_by_constants",
        null=True,
        blank=True,
        verbose_name="Пов'язаний довідник",
    )
    related_document = models.ForeignKey(
        "DocumentMetadata",
        on_delete=models.PROTECT,
        related_name="referenced_by_constants",
        null=True,
        blank=True,
        verbose_name="Пов'язаний документ",
    )
    related_enumeration = models.ForeignKey(
        "MetadataEnumeration",
        on_delete=models.PROTECT,
        related_name="constant_references",
        null=True,
        blank=True,
        verbose_name="Перечислення",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("identifier",)
        verbose_name = "Константа"
        verbose_name_plural = "Константи"

    def __str__(self):
        return self.synonym or self.identifier


class ConstantValue(models.Model):
    constant = models.ForeignKey(
        Constant,
        on_delete=models.CASCADE,
        related_name="values",
        verbose_name="Константа",
    )
    infobase = models.ForeignKey(
        "enterprise.InformationBase",
        on_delete=models.CASCADE,
        related_name="constant_values",
        verbose_name="Інформаційна база",
    )
    value = models.TextField(blank=True, verbose_name="Значення")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        unique_together = ("constant", "infobase")
        verbose_name = "Значення константи"
        verbose_name_plural = "Значення констант"

    def __str__(self):
        return f"{self.constant} - {self.infobase}"


class MetadataEnumeration(models.Model):
    identifier = models.CharField(max_length=100, unique=True, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    description = models.TextField(blank=True, verbose_name="Опис")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("identifier",)
        verbose_name = "Перечислення"
        verbose_name_plural = "Перечислення"

    def __str__(self):
        return self.synonym or self.identifier


class MetadataEnumerationValue(models.Model):
    enumeration = models.ForeignKey(
        MetadataEnumeration,
        on_delete=models.CASCADE,
        related_name="values",
        verbose_name="Перечислення",
    )
    identifier = models.CharField(max_length=100, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, verbose_name="Подання")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    sort_order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    is_active = models.BooleanField(default=True, verbose_name="Активне")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("sort_order", "id")
        unique_together = ("enumeration", "identifier")
        verbose_name = "Значення перечислення"
        verbose_name_plural = "Значення перечислень"

    def __str__(self):
        return self.synonym or self.identifier


class Directory(models.Model):
    CODE_SERIES_GLOBAL = "global"
    CODE_SERIES_BY_PARENT = "by_parent"
    CODE_SERIES_CHOICES = (
        (CODE_SERIES_GLOBAL, "У всьому довіднику"),
        (CODE_SERIES_BY_PARENT, "У межах підпорядкування"),
    )

    CODE_TYPE_NUMBER = "number"
    CODE_TYPE_TEXT = "text"
    CODE_TYPE_CHOICES = (
        (CODE_TYPE_NUMBER, "Числовий"),
        (CODE_TYPE_TEXT, "Текстовий"),
    )

    PRESENTATION_CODE = "code"
    PRESENTATION_NAME = "name"
    PRESENTATION_CHOICES = (
        (PRESENTATION_CODE, "У вигляді коду"),
        (PRESENTATION_NAME, "У вигляді найменування"),
    )

    identifier = models.CharField(max_length=100, unique=True, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="subordinate_directories",
        null=True,
        blank=True,
        verbose_name="Підпорядкований",
    )
    levels = models.PositiveIntegerField(default=1, verbose_name="Кількість рівнів")
    code_length = models.PositiveIntegerField(default=5, verbose_name="Довжина коду")
    name_length = models.PositiveIntegerField(default=25, verbose_name="Довжина найменування")
    code_series = models.CharField(
        max_length=20,
        choices=CODE_SERIES_CHOICES,
        default=CODE_SERIES_GLOBAL,
        verbose_name="Серії кодів",
    )
    code_type = models.CharField(
        max_length=20,
        choices=CODE_TYPE_CHOICES,
        default=CODE_TYPE_NUMBER,
        verbose_name="Тип коду",
    )
    main_presentation = models.CharField(
        max_length=20,
        choices=PRESENTATION_CHOICES,
        default=PRESENTATION_NAME,
        verbose_name="Основне представлення",
    )
    groups_on_top = models.BooleanField(default=False, verbose_name="Розміщувати групи зверху")
    auto_numbering = models.BooleanField(default=True, verbose_name="Автоматична нумерація")
    unique_control = models.BooleanField(default=True, verbose_name="Контроль унікальності")
    shared_item_group_form = models.BooleanField(default=False, verbose_name="Одна форма для елемента і групи")
    attributes = models.JSONField(default=list, blank=True, verbose_name="Реквізити")
    forms_metadata = models.JSONField(default=dict, blank=True, verbose_name="Форми")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("identifier",)
        verbose_name = "Довідник"
        verbose_name_plural = "Довідники"

    def __str__(self):
        return self.synonym or self.identifier


class DirectoryAttribute(models.Model):
    directory = models.ForeignKey(
        Directory,
        on_delete=models.CASCADE,
        related_name="requisites",
        verbose_name="Довідник",
    )
    identifier = models.CharField(max_length=100, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    value_type = models.CharField(
        max_length=20,
        choices=Constant.VALUE_TYPE_CHOICES,
        default=Constant.VALUE_TYPE_STRING,
        verbose_name="Тип значення",
    )
    length = models.PositiveIntegerField(default=10, verbose_name="Довжина")
    precision = models.PositiveIntegerField(default=0, verbose_name="Точність")
    unlimited = models.BooleanField(default=False, verbose_name="Необмежена")
    related_directory = models.ForeignKey(
        Directory,
        on_delete=models.PROTECT,
        related_name="referenced_by_requisites",
        null=True,
        blank=True,
        verbose_name="Пов'язаний довідник",
    )
    related_enumeration = models.ForeignKey(
        MetadataEnumeration,
        on_delete=models.PROTECT,
        related_name="directory_requisites",
        null=True,
        blank=True,
        verbose_name="Перечислення",
    )
    position = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("position", "id")
        unique_together = ("directory", "identifier")
        verbose_name = "Реквізит довідника"
        verbose_name_plural = "Реквізити довідників"

    def __str__(self):
        return self.synonym or self.identifier


class DirectoryElementFormMetadata(models.Model):
    directory = models.OneToOneField(
        Directory,
        on_delete=models.CASCADE,
        related_name="element_form",
        verbose_name="Довідник",
    )
    title = models.CharField(max_length=255, blank=True, verbose_name="Заголовок форми")
    columns = models.PositiveIntegerField(default=1, verbose_name="Колонок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("directory__identifier",)
        verbose_name = "Форма елемента довідника"
        verbose_name_plural = "Форми елементів довідників"

    def __str__(self):
        return self.title or f"Форма елемента: {self.directory}"


class DirectoryElementFormItem(models.Model):
    FIELD_KIND_SYSTEM = "system"
    FIELD_KIND_ATTRIBUTE = "attribute"
    FIELD_KIND_CHOICES = (
        (FIELD_KIND_SYSTEM, "Стандартне поле"),
        (FIELD_KIND_ATTRIBUTE, "Реквізит"),
    )

    SYSTEM_FIELD_CODE = "code"
    SYSTEM_FIELD_NAME = "name"
    SYSTEM_FIELD_PARENT = "parent"
    SYSTEM_FIELD_CHOICES = (
        (SYSTEM_FIELD_CODE, "Код"),
        (SYSTEM_FIELD_NAME, "Найменування"),
        (SYSTEM_FIELD_PARENT, "Батько"),
    )

    CONTROL_INPUT = "input"
    CONTROL_TEXTAREA = "textarea"
    CONTROL_NUMBER = "number"
    CONTROL_DATE = "date"
    CONTROL_DATETIME = "datetime"
    CONTROL_CHECKBOX = "checkbox"
    CONTROL_SELECT = "select"
    CONTROL_DIRECTORY_SELECT = "directory_select"
    CONTROL_CHOICES = (
        (CONTROL_INPUT, "Поле вводу"),
        (CONTROL_TEXTAREA, "Багаторядковий текст"),
        (CONTROL_NUMBER, "Число"),
        (CONTROL_DATE, "Дата"),
        (CONTROL_DATETIME, "Дата і час"),
        (CONTROL_CHECKBOX, "Прапорець"),
        (CONTROL_SELECT, "Список вибору"),
        (CONTROL_DIRECTORY_SELECT, "Поле вибору довідника"),
    )

    WIDTH_AUTO = "auto"
    WIDTH_HALF = "half"
    WIDTH_FULL = "full"
    WIDTH_CHOICES = (
        (WIDTH_AUTO, "Авто"),
        (WIDTH_HALF, "Половина"),
        (WIDTH_FULL, "На всю ширину"),
    )

    form = models.ForeignKey(
        DirectoryElementFormMetadata,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Форма",
    )
    field_kind = models.CharField(max_length=20, choices=FIELD_KIND_CHOICES, verbose_name="Вид поля")
    system_field = models.CharField(
        max_length=30,
        choices=SYSTEM_FIELD_CHOICES,
        blank=True,
        verbose_name="Стандартне поле",
    )
    attribute = models.ForeignKey(
        DirectoryAttribute,
        on_delete=models.PROTECT,
        related_name="element_form_items",
        null=True,
        blank=True,
        verbose_name="Реквізит",
    )
    label = models.CharField(max_length=255, blank=True, verbose_name="Напис")
    control_type = models.CharField(
        max_length=20,
        choices=CONTROL_CHOICES,
        default=CONTROL_INPUT,
        verbose_name="Елемент керування",
    )
    required = models.BooleanField(default=False, verbose_name="Обов'язковий")
    visible = models.BooleanField(default=True, verbose_name="Видимий")
    read_only = models.BooleanField(default=False, verbose_name="Тільки перегляд")
    width = models.CharField(max_length=20, choices=WIDTH_CHOICES, default=WIDTH_AUTO, verbose_name="Ширина")
    position = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    position_y = models.PositiveIntegerField(default=0, verbose_name="Позиція Y")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("form", "system_field"),
                condition=models.Q(field_kind="system"),
                name="unique_directory_element_form_system_field",
            ),
            models.UniqueConstraint(
                fields=("form", "attribute"),
                condition=models.Q(field_kind="attribute"),
                name="unique_directory_element_form_attribute",
            ),
        )
        verbose_name = "Елемент форми елемента довідника"
        verbose_name_plural = "Елементи форм елементів довідників"

    def __str__(self):
        return self.label or self.field_title

    @property
    def field_title(self):
        if self.field_kind == self.FIELD_KIND_SYSTEM:
            return self.get_system_field_display()
        if self.attribute_id:
            return self.attribute.synonym or self.attribute.identifier
        return ""


class DocumentMetadata(models.Model):
    NUMBER_TYPE_NUMBER = "number"
    NUMBER_TYPE_TEXT = "text"
    NUMBER_TYPE_CHOICES = (
        (NUMBER_TYPE_NUMBER, "Числовий"),
        (NUMBER_TYPE_TEXT, "Текстовий"),
    )

    PERIODICITY_NONE = "none"
    PERIODICITY_YEAR = "year"
    PERIODICITY_QUARTER = "quarter"
    PERIODICITY_MONTH = "month"
    PERIODICITY_DAY = "day"
    PERIODICITY_CHOICES = (
        (PERIODICITY_NONE, "Неперіодичний"),
        (PERIODICITY_YEAR, "Рік"),
        (PERIODICITY_QUARTER, "Квартал"),
        (PERIODICITY_MONTH, "Місяць"),
        (PERIODICITY_DAY, "День"),
    )

    identifier = models.CharField(max_length=100, unique=True, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    journal = models.CharField(max_length=100, blank=True, verbose_name="Журнал")
    numerator = models.CharField(max_length=100, blank=True, verbose_name="Нумератор")
    periodicity = models.CharField(
        max_length=20,
        choices=PERIODICITY_CHOICES,
        default=PERIODICITY_NONE,
        verbose_name="Періодичність",
    )
    number_type = models.CharField(
        max_length=20,
        choices=NUMBER_TYPE_CHOICES,
        default=NUMBER_TYPE_NUMBER,
        verbose_name="Тип номера",
    )
    number_length = models.PositiveIntegerField(default=9, verbose_name="Довжина номера")
    auto_numbering = models.BooleanField(default=True, verbose_name="Автоматична нумерація")
    unique_control = models.BooleanField(default=True, verbose_name="Контроль унікальності")
    allow_posting = models.BooleanField(default=False, verbose_name="Дозволити проведення документа")
    auto_delete_movements = models.BooleanField(default=True, verbose_name="Автоматичне видалення рухів")
    auto_row_numbering = models.BooleanField(default=True, verbose_name="Автоматична нумерація рядків")
    accounting = models.BooleanField(default=False, verbose_name="Бухгалтерський облік")
    calculation_accounting = models.BooleanField(default=False, verbose_name="Розрахунковий облік")
    operational_accounting = models.BooleanField(default=False, verbose_name="Оперативний облік")
    forms_metadata = models.JSONField(default=dict, blank=True, verbose_name="Форми")
    module_metadata = models.JSONField(default=dict, blank=True, verbose_name="Модуль документа")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("identifier",)
        verbose_name = "Документ"
        verbose_name_plural = "Документи"

    def __str__(self):
        return self.synonym or self.identifier


class DocumentFieldMetadata(models.Model):
    SECTION_HEADER = "header"
    SECTION_TABLE = "table"
    SECTION_CHOICES = (
        (SECTION_HEADER, "Реквізити шапки"),
        (SECTION_TABLE, "Реквізити табличної частини"),
    )

    TYPE_STRING = "string"
    TYPE_NUMBER = "number"
    TYPE_DATE = "date"
    TYPE_DATETIME = "datetime"
    TYPE_BOOLEAN = "boolean"
    TYPE_DIRECTORY = "directory"
    TYPE_DOCUMENT = "document"
    TYPE_ENUM = "enum"
    TYPE_TEXT = "text"
    DATA_TYPE_CHOICES = (
        (TYPE_STRING, "Рядок"),
        (TYPE_NUMBER, "Число"),
        (TYPE_DATE, "Дата"),
        (TYPE_DATETIME, "Дата і час"),
        (TYPE_BOOLEAN, "Так/Ні"),
        (TYPE_DIRECTORY, "Довідник"),
        (TYPE_DOCUMENT, "Документ"),
        (TYPE_ENUM, "Перечислення"),
        (TYPE_TEXT, "Текст"),
    )

    document = models.ForeignKey(
        DocumentMetadata,
        on_delete=models.CASCADE,
        related_name="fields",
        verbose_name="Документ",
    )
    section = models.CharField(
        max_length=20,
        choices=SECTION_CHOICES,
        default=SECTION_HEADER,
        verbose_name="Розділ",
    )
    identifier = models.CharField(max_length=100, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    data_type = models.CharField(
        max_length=20,
        choices=DATA_TYPE_CHOICES,
        default=TYPE_STRING,
        verbose_name="Тип даних",
    )
    length = models.PositiveIntegerField(default=10, verbose_name="Довжина")
    precision = models.PositiveIntegerField(default=0, verbose_name="Точність")
    required = models.BooleanField(default=False, verbose_name="Обов'язковий")
    default_value = models.TextField(blank=True, verbose_name="Значення за замовчуванням")
    related_directory = models.ForeignKey(
        Directory,
        on_delete=models.PROTECT,
        related_name="document_fields",
        null=True,
        blank=True,
        verbose_name="Пов'язаний довідник",
    )
    related_document = models.ForeignKey(
        DocumentMetadata,
        on_delete=models.PROTECT,
        related_name="referenced_by_fields",
        null=True,
        blank=True,
        verbose_name="Пов'язаний документ",
    )
    related_enumeration = models.ForeignKey(
        MetadataEnumeration,
        on_delete=models.PROTECT,
        related_name="document_fields",
        null=True,
        blank=True,
        verbose_name="Перечислення",
    )
    position = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("section", "position", "id")
        unique_together = ("document", "section", "identifier")
        verbose_name = "Реквізит документа"
        verbose_name_plural = "Реквізити документів"

    def __str__(self):
        return self.synonym or self.identifier


class DocumentFormMetadata(models.Model):
    document = models.OneToOneField(
        DocumentMetadata,
        on_delete=models.CASCADE,
        related_name="document_form",
        verbose_name="Документ",
    )
    title = models.CharField(max_length=255, blank=True, verbose_name="Заголовок форми")
    columns = models.PositiveIntegerField(default=1, verbose_name="Колонок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("document__identifier",)
        verbose_name = "Форма документа"
        verbose_name_plural = "Форми документів"

    def __str__(self):
        return self.title or f"Форма: {self.document}"


class DocumentFormItem(models.Model):
    ITEM_FIELD = "field"
    ITEM_TABLE_COLUMN = "table_column"
    ITEM_GROUP = "group"
    ITEM_CHOICES = (
        (ITEM_FIELD, "Реквізит"),
        (ITEM_TABLE_COLUMN, "Колонка табличної частини"),
        (ITEM_GROUP, "Група"),
    )
    SOURCE_METADATA = "metadata"
    SOURCE_SYSTEM = "system"
    SOURCE_CHOICES = (
        (SOURCE_METADATA, "Метадані"),
        (SOURCE_SYSTEM, "Системне поле"),
    )
    form = models.ForeignKey(
        DocumentFormMetadata,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Форма",
    )
    field = models.ForeignKey(
        DocumentFieldMetadata,
        on_delete=models.CASCADE,
        related_name="form_items",
        null=True,
        blank=True,
        verbose_name="Реквізит документа",
    )
    item_type = models.CharField(max_length=30, choices=ITEM_CHOICES, default=ITEM_FIELD, verbose_name="Тип елемента")
    source_type = models.CharField(max_length=30, choices=SOURCE_CHOICES, default=SOURCE_METADATA, verbose_name="Джерело")
    source_key = models.CharField(max_length=100, blank=True, verbose_name="Системне поле")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="Батьківський елемент",
    )
    title = models.CharField(max_length=255, blank=True, verbose_name="Заголовок")
    visible = models.BooleanField(default=True, verbose_name="Видимий")
    width = models.PositiveIntegerField(default=180, verbose_name="Ширина")
    position = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("field__section", "position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("form", "field"),
                name="unique_document_form_field",
            ),
        )
        verbose_name = "Елемент форми документа"
        verbose_name_plural = "Елементи форм документів"

    def __str__(self):
        return self.title or self.field_title or self.source_key

    @property
    def field_title(self):
        return (self.field.synonym or self.field.identifier) if self.field_id else self.source_key


class DocumentInstance(models.Model):
    metadata = models.ForeignKey(
        DocumentMetadata,
        on_delete=models.PROTECT,
        related_name="instances",
        verbose_name="Метадані документа",
    )
    number = models.CharField(max_length=100, blank=True, verbose_name="Номер")
    date = models.DateTimeField(null=True, blank=True, verbose_name="Дата")
    header_values = models.JSONField(default=dict, blank=True, verbose_name="Значення шапки")
    posted = models.BooleanField(default=False, verbose_name="Проведений")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("-date", "-id")
        verbose_name = "Екземпляр документа"
        verbose_name_plural = "Екземпляри документів"

    def __str__(self):
        return f"{self.metadata} {self.number}".strip()


class DocumentRow(models.Model):
    instance = models.ForeignKey(
        DocumentInstance,
        on_delete=models.CASCADE,
        related_name="rows",
        verbose_name="Документ",
    )
    position = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    values = models.JSONField(default=dict, blank=True, verbose_name="Значення")

    class Meta:
        ordering = ("position", "id")
        verbose_name = "Рядок документа"
        verbose_name_plural = "Рядки документів"

    def __str__(self):
        return f"{self.instance} / {self.position}"


class MetadataJournal(models.Model):
    TYPE_NORMAL = "normal"
    TYPE_GENERAL = "general"
    TYPE_ADDITIONAL = "additional"
    TYPE_CHOICES = (
        (TYPE_NORMAL, "Звичайний"),
        (TYPE_GENERAL, "Загальний"),
        (TYPE_ADDITIONAL, "Додатковий"),
    )

    identifier = models.CharField(max_length=100, unique=True, verbose_name="Ідентифікатор")
    synonym = models.CharField(max_length=255, blank=True, verbose_name="Синонім")
    comment = models.TextField(blank=True, verbose_name="Коментар")
    journal_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default=TYPE_NORMAL,
        verbose_name="Тип журналу",
    )
    description = models.TextField(blank=True, verbose_name="Опис")
    forms_metadata = models.JSONField(default=dict, blank=True, verbose_name="Форми")
    module_metadata = models.JSONField(default=dict, blank=True, verbose_name="Модуль журналу")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        ordering = ("identifier",)
        verbose_name = "Журнал"
        verbose_name_plural = "Журнали"

    def __str__(self):
        return self.synonym or self.identifier


class MetadataJournalDocument(models.Model):
    journal = models.ForeignKey(
        MetadataJournal,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name="Журнал",
    )
    document_type = models.ForeignKey(
        DocumentMetadata,
        on_delete=models.CASCADE,
        related_name="journals",
        verbose_name="Тип документа",
    )
    sort_order = models.PositiveIntegerField(default=0, verbose_name="Порядок")

    class Meta:
        ordering = ("sort_order", "id")
        unique_together = ("journal", "document_type")
        verbose_name = "Документ журналу"
        verbose_name_plural = "Документи журналу"

    def __str__(self):
        return str(self.document_type)


class MetadataJournalColumn(models.Model):
    SOURCE_SYSTEM = "system"
    SOURCE_DOCUMENT_FIELD = "document_field"
    SOURCE_EXPRESSION = "expression"
    SOURCE_TYPE_CHOICES = (
        (SOURCE_SYSTEM, "Системне поле"),
        (SOURCE_DOCUMENT_FIELD, "Реквізит документа"),
        (SOURCE_EXPRESSION, "Вираз"),
    )

    journal = models.ForeignKey(
        MetadataJournal,
        on_delete=models.CASCADE,
        related_name="columns",
        verbose_name="Журнал",
    )
    identifier = models.CharField(max_length=100, verbose_name="Ідентифікатор")
    title = models.CharField(max_length=255, verbose_name="Заголовок")
    source_type = models.CharField(
        max_length=20,
        choices=SOURCE_TYPE_CHOICES,
        default=SOURCE_SYSTEM,
        verbose_name="Джерело даних",
    )
    source_field = models.CharField(max_length=100, blank=True, verbose_name="Поле джерела")
    document_field = models.ForeignKey(
        DocumentFieldMetadata,
        on_delete=models.SET_NULL,
        related_name="journal_columns",
        null=True,
        blank=True,
        verbose_name="Реквізит документа",
    )
    expression = models.TextField(blank=True, verbose_name="Вираз")
    width = models.PositiveIntegerField(default=120, verbose_name="Ширина")
    sort_order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    is_visible = models.BooleanField(default=True, verbose_name="Видимість")

    class Meta:
        ordering = ("sort_order", "id")
        unique_together = ("journal", "identifier")
        verbose_name = "Графа журналу"
        verbose_name_plural = "Графи журналів"

    def __str__(self):
        return self.title or self.identifier


class ConfiguratorAccess(models.Model):
    class Meta:
        managed = False
        default_permissions = ()
        permissions = (
            ("access_configurator", "Доступ до конфігуратора"),
        )
        verbose_name = "Доступ до конфігуратора"
        verbose_name_plural = "Доступи до конфігуратора"
