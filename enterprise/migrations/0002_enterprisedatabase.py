from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("enterprise", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="EnterpriseDatabase",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("alias", models.SlugField(max_length=100, unique=True, verbose_name="Alias")),
                ("display_name", models.CharField(max_length=255, verbose_name="Назва")),
                (
                    "engine",
                    models.CharField(
                        default="django.db.backends.sqlite3",
                        editable=False,
                        max_length=200,
                        verbose_name="Драйвер",
                    ),
                ),
                ("name", models.CharField(max_length=500, verbose_name="Файл бази даних")),
                ("is_active", models.BooleanField(default=True, verbose_name="Активна")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
            ],
            options={
                "verbose_name": "База даних підприємства",
                "verbose_name_plural": "Бази даних підприємства",
                "db_table": "enterprise_database",
                "ordering": ("display_name", "alias"),
            },
        ),
    ]
