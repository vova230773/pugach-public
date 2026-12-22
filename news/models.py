from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from urllib.parse import urlsplit


class AIPrompt(models.Model):
    operation_key = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    system_prompt = models.TextField()
    user_template = models.TextField()
    original_system_prompt = models.TextField()
    original_user_template = models.TextField()
    model_name = models.CharField(max_length=100)
    original_model_name = models.CharField(max_length=100)
    variables = models.JSONField(default=list)
    input_kind = models.CharField(max_length=20)
    request_parameters = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_prompt_updates")

    class Meta:
        ordering = ("id",)
        verbose_name = "Промпт ШІ"
        verbose_name_plural = "Промпти ШІ"


class AIPromptRevision(models.Model):
    prompt = models.ForeignKey(AIPrompt, on_delete=models.CASCADE, related_name="revisions")
    version = models.PositiveIntegerField()
    system_prompt = models.TextField()
    user_template = models.TextField()
    model_name = models.CharField(max_length=100)
    action = models.CharField(max_length=20, choices=[("seed", "Початковий промпт"), ("save", "Збереження"), ("reset", "Відновлення початкового промпту")])
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_prompt_revisions")

    class Meta:
        ordering = ("-version",)
        constraints = [models.UniqueConstraint(fields=("prompt", "version"), name="unique_ai_prompt_revision")]


class UserNews(models.Model):
    MAIN = "main"
    PRESENTATIONS = "presentations"
    journal_kind = models.CharField(max_length=20, default=MAIN, db_index=True,
        choices=((MAIN, "Основний журнал"), (PRESENTATIONS, "Журнал презентацій")))

    SHORT_OUTPUT_EXCLUDE = "exclude"
    SHORT_OUTPUT_INCLUDE = "short"
    SHORT_OUTPUT_CHOICES = (
        (SHORT_OUTPUT_EXCLUDE, "не включати"),
        (SHORT_OUTPUT_INCLUDE, "включити в коротке"),
    )

    WIDE_OUTPUT_EXCLUDE = "exclude"
    WIDE_OUTPUT_1 = "wide_1"
    WIDE_OUTPUT_2 = "wide_2"
    WIDE_OUTPUT_CONCLUSION = "conclusion"
    WIDE_OUTPUT_CHOICES = (
        (WIDE_OUTPUT_EXCLUDE, "не включати"),
        (WIDE_OUTPUT_1, "включити в широке 1"),
        (WIDE_OUTPUT_2, "включити в широке 2"),
        (WIDE_OUTPUT_CONCLUSION, "це висновок"),
    )

    title = models.CharField(max_length=250, verbose_name="Заголовок")
    sentence_summary = models.CharField(
        max_length=500,
        verbose_name="Короткий опис в одному реченні",
    )
    country = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Країна",
    )
    paragraph_summary = models.TextField(
        verbose_name="Короткий опис в абзаці",
    )
    event_time = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Час події",
    )
    original_url = models.URLField(
        max_length=1000,
        verbose_name="Посилання на оригінал новини",
    )
    source_photo = models.FileField(upload_to="telegram_news/", blank=True, verbose_name="Фото джерела")
    attachment = models.FileField(
        upload_to="news_attachments/%Y/%m/",
        blank=True,
        verbose_name="Приєднаний файл",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_news",
        verbose_name="Створив",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_news",
        verbose_name="Останнім редагував",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Останнє редагування")
    is_editing_locked = models.BooleanField(
        default=False,
        verbose_name="Редагування заблоковано",
    )
    editing_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="open_news_cards",
    )
    editing_expires_at = models.DateTimeField(null=True, blank=True)
    editing_token = models.UUIDField(null=True, blank=True)
    wide_output = models.CharField(
        max_length=20,
        choices=WIDE_OUTPUT_CHOICES,
        default=WIDE_OUTPUT_EXCLUDE,
        verbose_name="Висновок",
    )
    short_output = models.CharField(
        max_length=20,
        choices=SHORT_OUTPUT_CHOICES,
        default=SHORT_OUTPUT_EXCLUDE,
        verbose_name="Коротке",
    )
    rating = models.IntegerField(
        blank=True,
        null=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name="Рейтинг",
    )
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="locked_news",
        blank=True,
        null=True,
        verbose_name="Заблокував",
    )
    locked_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name="Заблоковано",
    )

    sort_order = models.IntegerField(default=0, db_index=True, verbose_name="Порядок")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("original_url",),
            condition=models.Q(journal_kind="presentations") & ~models.Q(original_url=""),
            name="unique_presentation_news_url")]
        db_table = "user_news"
        ordering = ("sort_order", "-created_at", "-id")
        verbose_name = "Новина користувача"
        verbose_name_plural = "Новини користувачів"
        permissions = (
            ("can_use_news_journal", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043d\u043e\u0432\u0438\u043d"),
            ("can_use_my_cabinet", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041c\u0456\u0439 \u041a\u0430\u0431\u0456\u043d\u0435\u0442"),
            ("can_use_employee_cabinet", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041a\u0430\u0431\u0456\u043d\u0435\u0442 \u041f\u0440\u0430\u0446\u0456\u0432\u043d\u0438\u043a\u0430"),
        )

    def __str__(self):
        return self.title

    @property
    def original_site_name(self):
        return urlsplit(self.original_url).hostname or self.original_url

    @property
    def original_site_icon(self):
        parsed_url = urlsplit(self.original_url)
        if not parsed_url.scheme or not parsed_url.netloc:
            return ""
        return f"{parsed_url.scheme}://{parsed_url.netloc}/favicon.ico"


class TelegramScanState(models.Model):
    state = models.CharField(max_length=20, default="idle")
    message = models.TextField(blank=True)
    current = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    added = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)


class TelegramChannel(models.Model):
    name = models.CharField(max_length=255, verbose_name="Назва")
    channel_url = models.URLField(max_length=1000, unique=True, verbose_name="Адреса каналу")
    channel_id = models.BigIntegerField(null=True, blank=True)
    last_message_id = models.PositiveBigIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Активний")
    last_fetch_at = models.DateTimeField(null=True, blank=True)
    last_fetch_status = models.CharField(max_length=30, blank=True)
    last_fetch_error = models.TextField(blank=True)
    last_scan_new_count = models.PositiveIntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("name", "id")
        verbose_name = "Telegram-канал"
        verbose_name_plural = "Telegram-канали"

    def __str__(self):
        return self.name


class TelegramNewsItem(models.Model):
    channel = models.ForeignKey(TelegramChannel, on_delete=models.CASCADE, related_name="news_items")
    message_id = models.PositiveBigIntegerField()
    title = models.CharField(max_length=500)
    text = models.TextField(blank=True)
    search_text = models.TextField(blank=True)
    link = models.URLField(max_length=1000)
    photo = models.FileField(upload_to="telegram_news/", blank=True)
    published_at = models.DateTimeField(db_index=True)
    is_selected = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-published_at", "-id")
        constraints = [models.UniqueConstraint(fields=("channel", "message_id"), name="unique_telegram_channel_message")]

    def save(self, *args, **kwargs):
        self.search_text = f"{self.title}\n{self.text}".casefold()
        super().save(*args, **kwargs)


class RSSSource(models.Model):
    name = models.CharField(max_length=255, verbose_name="Назва")
    feed_url = models.URLField(max_length=1000, unique=True, verbose_name="RSS URL")
    site_url = models.URLField(max_length=1000, blank=True, verbose_name="Сайт")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="Активне")
    sort_order = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")
    last_fetch_at = models.DateTimeField(blank=True, null=True, verbose_name="Останнє читання")
    last_fetch_status = models.CharField(max_length=50, blank=True, verbose_name="Статус читання")
    last_fetch_error = models.TextField(blank=True, verbose_name="Помилка читання")
    last_scan_new_count = models.PositiveIntegerField(default=0, verbose_name="Нових після сканування")

    class Meta:
        db_table = "news_rss_source"
        ordering = ("sort_order", "name", "id")
        verbose_name = "RSS-джерело"
        verbose_name_plural = "RSS-джерела"

    def __str__(self):
        return self.name


class RSSNewsItem(models.Model):
    source = models.ForeignKey(
        RSSSource,
        on_delete=models.CASCADE,
        related_name="news_items",
        verbose_name="RSS-джерело",
    )
    item_uid = models.CharField(max_length=64, unique=True, verbose_name="UID")
    title = models.CharField(max_length=500, verbose_name="Заголовок")
    description = models.TextField(blank=True, verbose_name="Опис")
    search_text = models.TextField(blank=True, verbose_name="Текст для пошуку")
    link = models.URLField(max_length=2000, blank=True, verbose_name="Посилання")
    original_source_name = models.CharField(max_length=255, blank=True, verbose_name="Оригінальне джерело")
    image_url = models.URLField(max_length=2000, blank=True, verbose_name="Зображення")
    published_at = models.DateTimeField(blank=True, null=True, db_index=True, verbose_name="Опубліковано")
    is_selected = models.BooleanField(default=False, db_index=True, verbose_name="Виділено")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        db_table = "news_rss_item"
        ordering = ("-published_at", "-id")
        verbose_name = "RSS-новина"
        verbose_name_plural = "RSS-новини"
        indexes = (
            models.Index(fields=("source", "published_at")),
            models.Index(fields=("is_selected", "published_at")),
        )

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.search_text = f"{self.title or ''}\n{self.description or ''}\n{self.original_source_name or ''}".casefold()
        super().save(*args, **kwargs)

    @property
    def source_name(self):
        return self.original_source_name or self.source.name

    @property
    def published_display(self):
        if not self.published_at:
            return "—"
        from django.utils import timezone

        return timezone.localtime(self.published_at).strftime("%d.%m.%Y %H:%M")


class RSSKeywordSet(models.Model):
    name = models.CharField(max_length=255, verbose_name="Назва")
    keywords = models.TextField(verbose_name="Ключові слова")
    is_default = models.BooleanField(default=False, db_index=True, verbose_name="За замовчуванням")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="rss_keyword_sets",
        verbose_name="Створив",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        db_table = "news_rss_keyword_set"
        ordering = ("name", "id")
        verbose_name = "Набір ключових слів RSS"
        verbose_name_plural = "Набори ключових слів RSS"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            RSSKeywordSet.objects.exclude(pk=self.pk).filter(is_default=True).update(is_default=False)


class NewsNote(models.Model):
    article = models.ForeignKey(
        UserNews,
        on_delete=models.CASCADE,
        related_name="notes",
        verbose_name="Новина",
    )
    text = models.TextField(verbose_name="Примітка")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="news_notes",
        verbose_name="Автор",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")

    class Meta:
        db_table = "news_note"
        ordering = ("-created_at", "-id")
        verbose_name = "Примітка до новини"
        verbose_name_plural = "Примітки до новин"

    def __str__(self):
        return f"{self.author}: {self.text[:60]}"
