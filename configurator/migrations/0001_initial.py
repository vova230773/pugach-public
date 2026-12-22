from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="ConfiguratorAccess",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ],
            options={
                "verbose_name": "Доступ до конфігуратора",
                "verbose_name_plural": "Доступи до конфігуратора",
                "permissions": (("access_configurator", "Доступ до конфігуратора"),),
                "default_permissions": (),
                "managed": False,
            },
        ),
    ]
