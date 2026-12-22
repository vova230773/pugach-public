from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0018_usernews_event_time"),
    ]

    operations = [
        migrations.AddField(
            model_name="rsssource",
            name="last_scan_new_count",
            field=models.PositiveIntegerField(default=0, verbose_name="Нових після сканування"),
        ),
    ]
