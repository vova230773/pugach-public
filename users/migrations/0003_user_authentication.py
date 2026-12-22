from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("users", "0002_user_special_rights")]

    operations = [
        migrations.AddField(
            model_name="user", name="inn",
            field=models.CharField(blank=True, max_length=10, null=True, unique=True, verbose_name="Ідентифікаційний код"),
        ),
        migrations.AddField(
            model_name="user", name="akod",
            field=models.CharField(blank=True, default="", max_length=12, verbose_name="Авторизаційний код"),
        ),
        migrations.CreateModel(
            name="RegistrationRateLimit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=64, unique=True)),
                ("window", models.BigIntegerField()),
                ("count", models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.CreateModel(
            name="PendingRegistration",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
