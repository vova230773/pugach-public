# Generated manually after removing counterpart access models.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('core', '0007_remove_order_subsystem'),
    ]

    operations = [
        migrations.DeleteModel(
            name='Priv',
        ),
        migrations.DeleteModel(
            name='Counterparts',
        ),
        migrations.DeleteModel(
            name='contrgrupp',
        ),
        migrations.RunSQL(
            sql=[
                (
                    "DELETE FROM auth_permission "
                    "WHERE content_type_id IN ("
                    "SELECT id FROM django_content_type "
                    "WHERE app_label = 'core' "
                    "AND model IN ('priv', 'counterparts', 'contrgrupp')"
                    ");"
                ),
                (
                    "DELETE FROM django_content_type "
                    "WHERE app_label = 'core' "
                    "AND model IN ('priv', 'counterparts', 'contrgrupp');"
                ),
            ],
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
