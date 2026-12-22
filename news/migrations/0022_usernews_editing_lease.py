from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("news", "0021_create_publika_rss_source"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="usernews", name="editing_user",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name="open_news_cards", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="usernews", name="editing_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="usernews", name="editing_token",
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
