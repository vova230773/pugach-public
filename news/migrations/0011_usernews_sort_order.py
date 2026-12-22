from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0010_alter_usernews_wide_output"),
    ]

    operations = [
        migrations.AddField(
            model_name="usernews",
            name="sort_order",
            field=models.IntegerField(db_index=True, default=0, verbose_name="Порядок"),
        ),
        migrations.AlterModelOptions(
            name="usernews",
            options={
                "ordering": ("sort_order", "-created_at", "-id"),
                "permissions": (
                    ("can_use_news_journal", "Користувач новин"),
                    ("can_use_my_cabinet", "Користувач підсистеми Мій Кабінет"),
                    ("can_use_employee_cabinet", "Користувач підсистеми Кабінет Працівника"),
                ),
                "verbose_name": "Новина користувача",
                "verbose_name_plural": "Новини користувачів",
            },
        ),
    ]
