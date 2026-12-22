from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("news", "0004_usernews_attachment"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="usernews",
            options={
                "ordering": ("-created_at", "-id"),
                "permissions": (("can_use_news_journal", "Користувач новин"),),
                "verbose_name": "Новина користувача",
                "verbose_name_plural": "Новина користувача?",
            },
        ),
    ]
