from django.db import migrations


def add_source(apps, schema_editor):
    apps.get_model("news", "RSSSource").objects.using(schema_editor.connection.alias).get_or_create(
        feed_url="https://www.pizzint.watch/intel",
        defaults={"name":"PizzINT Intel", "site_url":"https://www.pizzint.watch/intel", "is_active":True})


class Migration(migrations.Migration):
    dependencies = [("news", "0025_default_telegram_channel")]
    operations = [migrations.RunPython(add_source, migrations.RunPython.noop)]
