from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("configurator", "0012_document_form"),
    ]

    operations = [
        migrations.AlterField(
            model_name="documentformitem",
            name="field",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="form_items",
                to="configurator.documentfieldmetadata",
                verbose_name="Реквізит документа",
            ),
        ),
        migrations.AddField(
            model_name="documentformitem",
            name="item_type",
            field=models.CharField(
                choices=[
                    ("field", "Реквізит"),
                    ("table_column", "Колонка табличної частини"),
                    ("group", "Група"),
                ],
                default="field",
                max_length=30,
                verbose_name="Тип елемента",
            ),
        ),
        migrations.AddField(
            model_name="documentformitem",
            name="source_type",
            field=models.CharField(
                choices=[("metadata", "Метадані"), ("system", "Системне поле")],
                default="metadata",
                max_length=30,
                verbose_name="Джерело",
            ),
        ),
        migrations.AddField(
            model_name="documentformitem",
            name="source_key",
            field=models.CharField(blank=True, max_length=100, verbose_name="Системне поле"),
        ),
        migrations.AddField(
            model_name="documentformitem",
            name="parent",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="children",
                to="configurator.documentformitem",
                verbose_name="Батьківський елемент",
            ),
        ),
    ]
