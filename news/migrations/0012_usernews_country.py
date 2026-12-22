from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0011_usernews_sort_order"),
    ]

    operations = [
        migrations.AddField(
            model_name="usernews",
            name="country",
            field=models.CharField(blank=True, max_length=100, verbose_name="Країна"),
        ),
    ]
