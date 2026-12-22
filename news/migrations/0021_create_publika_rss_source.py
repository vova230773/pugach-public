from django.db import migrations


def create_publika_source(apps, schema_editor):
    RSSSource = apps.get_model("news", "RSSSource")
    RSSSource.objects.get_or_create(
        feed_url="https://www.publika.ua/",
        defaults={
            "name": "publika.ua",
            "site_url": "https://www.publika.ua/",
            "is_active": True,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0020_rssnewsitem_source_name_image"),
    ]

    operations = [
        migrations.RunPython(create_publika_source, migrations.RunPython.noop),
    ]
