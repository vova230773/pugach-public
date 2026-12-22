from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0012_usernews_country"),
    ]

    operations = [
        migrations.CreateModel(
            name="RSSSource",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=255, verbose_name="Назва")),
                ("feed_url", models.URLField(max_length=1000, unique=True, verbose_name="RSS URL")),
                ("site_url", models.URLField(blank=True, max_length=1000, verbose_name="Сайт")),
                ("is_active", models.BooleanField(db_index=True, default=True, verbose_name="Активне")),
                ("sort_order", models.PositiveIntegerField(db_index=True, default=0, verbose_name="Порядок")),
            ],
            options={
                "verbose_name": "RSS-джерело",
                "verbose_name_plural": "RSS-джерела",
                "db_table": "news_rss_source",
                "ordering": ("sort_order", "name", "id"),
            },
        ),
    ]
