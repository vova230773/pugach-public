from django.db import models


class EnterpriseDatabase(models.Model):
    alias = models.SlugField(max_length=100, unique=True, verbose_name="Alias")
    display_name = models.CharField(max_length=255, verbose_name="Назва")
    engine = models.CharField(
        max_length=200,
        default="django.db.backends.sqlite3",
        editable=False,
        verbose_name="Драйвер",
    )
    name = models.CharField(max_length=500, verbose_name="Файл бази даних")
    is_active = models.BooleanField(default=True, verbose_name="Активна")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        db_table = "enterprise_database"
        ordering = ("display_name", "alias")
        verbose_name = "База даних підприємства"
        verbose_name_plural = "Бази даних підприємства"

    def __str__(self):
        return f"{self.display_name} ({self.alias})"


class InformationBase(models.Model):
    display_name = models.CharField(max_length=255, verbose_name="Назва")
    database_alias = models.CharField(
        max_length=100,
        verbose_name="База даних Django",
        help_text="Використовується тільки alias з налаштувань DATABASES.",
    )
    is_active = models.BooleanField(default=True, verbose_name="Активна")
    sort_order = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Порядок")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Створено")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Оновлено")

    class Meta:
        db_table = "enterprise_information_base"
        ordering = ("sort_order", "display_name", "id")
        verbose_name = "Інформаційна база"
        verbose_name_plural = "Інформаційні бази"

    def __str__(self):
        return self.display_name
