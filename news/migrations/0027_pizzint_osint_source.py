from django.db import migrations


def add_source(apps, schema_editor):
    apps.get_model("news", "RSSSource").objects.using(schema_editor.connection.alias).get_or_create(
        feed_url="https://www.pizzint.watch/api/osint-feed?includeMedia=1&limit=100",
        defaults={"name":"PizzINT OSINT Feed", "site_url":"https://www.pizzint.watch/", "is_active":True})


class Migration(migrations.Migration):
    dependencies = [("news", "0026_pizzint_source")]
    operations = [migrations.RunPython(add_source, migrations.RunPython.noop)]
