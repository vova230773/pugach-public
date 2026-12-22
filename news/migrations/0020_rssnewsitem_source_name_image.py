from django.db import migrations, models


def create_ukrnet_source(apps, schema_editor):
    RSSSource = apps.get_model("news", "RSSSource")
    RSSSource.objects.get_or_create(
        feed_url="https://www.ukr.net/news/main.html",
        defaults={
            "name": "UKR.NET",
            "site_url": "https://www.ukr.net/",
            "is_active": True,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0019_rsssource_last_scan_new_count"),
    ]

    operations = [
        migrations.AddField(
            model_name="rssnewsitem",
            name="original_source_name",
            field=models.CharField(blank=True, max_length=255, verbose_name="Оригінальне джерело"),
        ),
        migrations.AddField(
            model_name="rssnewsitem",
            name="image_url",
            field=models.URLField(blank=True, max_length=2000, verbose_name="Зображення"),
        ),
        migrations.RunPython(create_ukrnet_source, migrations.RunPython.noop),
    ]
