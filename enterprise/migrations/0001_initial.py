from django.db import migrations, models


def create_default_information_base(apps, schema_editor):
    InformationBase = apps.get_model("enterprise", "InformationBase")
    InformationBase.objects.get_or_create(
        database_alias="default",
        defaults={
            "display_name": "Основна інформаційна база",
            "is_active": True,
            "sort_order": 0,
        },
    )


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="InformationBase",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("display_name", models.CharField(max_length=255, verbose_name="Назва")),
                (
                    "database_alias",
                    models.CharField(
                        help_text="Використовується тільки alias з налаштувань DATABASES.",
                        max_length=100,
                        verbose_name="База даних Django",
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Активна")),
                ("sort_order", models.PositiveIntegerField(db_index=True, default=0, verbose_name="Порядок")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
            ],
            options={
                "verbose_name": "Інформаційна база",
                "verbose_name_plural": "Інформаційні бази",
                "db_table": "enterprise_information_base",
                "ordering": ("sort_order", "display_name", "id"),
            },
        ),
        migrations.RunPython(create_default_information_base, migrations.RunPython.noop),
    ]
