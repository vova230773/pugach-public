from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("configurator", "0010_metadataenumeration_alter_constant_value_type_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="constant",
            name="related_directory",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="referenced_by_constants",
                to="configurator.directory",
                verbose_name="Пов'язаний довідник",
            ),
        ),
        migrations.AddField(
            model_name="constant",
            name="related_document",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="referenced_by_constants",
                to="configurator.documentmetadata",
                verbose_name="Пов'язаний документ",
            ),
        ),
        migrations.AddField(
            model_name="constant",
            name="related_enumeration",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="constant_references",
                to="configurator.metadataenumeration",
                verbose_name="Перечислення",
            ),
        ),
        migrations.AlterField(
            model_name="constant",
            name="value_type",
            field=models.CharField(
                choices=[
                    ("string", "Рядок"),
                    ("number", "Число"),
                    ("date", "Дата"),
                    ("boolean", "Булево"),
                    ("directory", "Довідник"),
                    ("document", "Документ"),
                    ("enum", "Перечислення"),
                ],
                default="string",
                max_length=20,
                verbose_name="Тип значення",
            ),
        ),
    ]
