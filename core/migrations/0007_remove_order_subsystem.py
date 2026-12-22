# Generated manually while removing the retired order app.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('core', '0006_licenss_link_mg_ip_address'),
    ]

    operations = [
        migrations.RunSQL(
            sql=[
                'DROP TABLE IF EXISTS "Order";',
                (
                    "DELETE FROM auth_permission "
                    "WHERE content_type_id IN ("
                    "SELECT id FROM django_content_type WHERE app_label = 'order'"
                    ");"
                ),
                "DELETE FROM django_content_type WHERE app_label = 'order';",
                "DELETE FROM django_migrations WHERE app = 'order';",
            ],
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
