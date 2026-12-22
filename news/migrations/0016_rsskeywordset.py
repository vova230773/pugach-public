from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


DEFAULT_KEYWORDS = (
    "росія, росия, путін, зеленський, лавров, пєсков, корецький, "
    "федоров, нгу, сбу, єс, польща, кремль, трамп, сша, білорусь, лукашенко"
)


def create_default_keyword_set(apps, schema_editor):
    RSSKeywordSet = apps.get_model("news", "RSSKeywordSet")
    RSSKeywordSet.objects.get_or_create(
        name="Основний",
        defaults={
            "keywords": DEFAULT_KEYWORDS,
            "is_default": True,
        },
    )


def remove_default_keyword_set(apps, schema_editor):
    RSSKeywordSet = apps.get_model("news", "RSSKeywordSet")
    RSSKeywordSet.objects.filter(name="Основний", keywords=DEFAULT_KEYWORDS).delete()


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("news", "0015_rssnewsitem"),
    ]

    operations = [
        migrations.CreateModel(
            name="RSSKeywordSet",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=255, verbose_name="Назва")),
                ("keywords", models.TextField(verbose_name="Ключові слова")),
                ("is_default", models.BooleanField(db_index=True, default=False, verbose_name="За замовчуванням")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="rss_keyword_sets",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Створив",
                    ),
                ),
            ],
            options={
                "verbose_name": "Набір ключових слів RSS",
                "verbose_name_plural": "Набори ключових слів RSS",
                "db_table": "news_rss_keyword_set",
                "ordering": ("name", "id"),
            },
        ),
        migrations.RunPython(create_default_keyword_set, remove_default_keyword_set),
    ]
