from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0014_rsssource_fetch_metadata"),
    ]

    operations = [
        migrations.CreateModel(
            name="RSSNewsItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("item_uid", models.CharField(max_length=64, unique=True, verbose_name="UID")),
                ("title", models.CharField(max_length=500, verbose_name="Заголовок")),
                ("description", models.TextField(blank=True, verbose_name="Опис")),
                ("search_text", models.TextField(blank=True, verbose_name="Текст для пошуку")),
                ("link", models.URLField(blank=True, max_length=2000, verbose_name="Посилання")),
                ("published_at", models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="Опубліковано")),
                ("is_selected", models.BooleanField(db_index=True, default=False, verbose_name="Виділено")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Створено")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Оновлено")),
                (
                    "source",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="news_items",
                        to="news.rsssource",
                        verbose_name="RSS-джерело",
                    ),
                ),
            ],
            options={
                "verbose_name": "RSS-новина",
                "verbose_name_plural": "RSS-новини",
                "db_table": "news_rss_item",
                "ordering": ("-published_at", "-id"),
                "indexes": [
                    models.Index(fields=["source", "published_at"], name="news_rss_it_source__2205d0_idx"),
                    models.Index(fields=["is_selected", "published_at"], name="news_rss_it_is_sele_a85a65_idx"),
                ],
            },
        ),
    ]
