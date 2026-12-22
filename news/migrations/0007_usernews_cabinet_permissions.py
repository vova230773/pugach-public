from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("news", "0006_alter_usernews_options"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="usernews",
            options={
                "ordering": ("-created_at", "-id"),
                "permissions": (
                    ("can_use_news_journal", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043d\u043e\u0432\u0438\u043d"),
                    ("can_use_my_cabinet", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041c\u0456\u0439 \u041a\u0430\u0431\u0456\u043d\u0435\u0442"),
                    ("can_use_employee_cabinet", "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041a\u0430\u0431\u0456\u043d\u0435\u0442 \u041f\u0440\u0430\u0446\u0456\u0432\u043d\u0438\u043a\u0430"),
                ),
                "verbose_name": "\u041d\u043e\u0432\u0438\u043d\u0430 \u043a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447\u0430",
                "verbose_name_plural": "\u041d\u043e\u0432\u0438\u043d\u0438 \u043a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447\u0456\u0432",
            },
        ),
    ]
