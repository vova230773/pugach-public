from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0013_rsssource"),
    ]

    operations = [
        migrations.AddField(
            model_name="rsssource",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, null=True, verbose_name="Створено"),
        ),
        migrations.AddField(
            model_name="rsssource",
            name="last_fetch_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Останнє читання"),
        ),
        migrations.AddField(
            model_name="rsssource",
            name="last_fetch_error",
            field=models.TextField(blank=True, verbose_name="Помилка читання"),
        ),
        migrations.AddField(
            model_name="rsssource",
            name="last_fetch_status",
            field=models.CharField(blank=True, max_length=50, verbose_name="Статус читання"),
        ),
        migrations.AddField(
            model_name="rsssource",
            name="updated_at",
            field=models.DateTimeField(auto_now=True, null=True, verbose_name="Оновлено"),
        ),
        migrations.AlterField(
            model_name="rsssource",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, verbose_name="Створено"),
        ),
        migrations.AlterField(
            model_name="rsssource",
            name="updated_at",
            field=models.DateTimeField(auto_now=True, verbose_name="Оновлено"),
        ),
    ]
