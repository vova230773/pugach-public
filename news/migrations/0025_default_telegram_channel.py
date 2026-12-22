from django.db import migrations


def add_channel(apps, schema_editor):
    apps.get_model("news", "TelegramChannel").objects.get_or_create(
        channel_url="https://t.me/realukrainereal", defaults={"name": "realukrainereal", "is_active": True})


class Migration(migrations.Migration):
    dependencies = [("news", "0024_telegram_search_text")]
    operations = [migrations.RunPython(add_channel, migrations.RunPython.noop)]
