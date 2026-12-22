from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0017_usernews_rating"),
    ]

    operations = [
        migrations.AddField(
            model_name="usernews",
            name="event_time",
            field=models.CharField(blank=True, max_length=255, verbose_name="Час події"),
        ),
    ]
