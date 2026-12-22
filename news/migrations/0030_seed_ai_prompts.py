from django.db import migrations


def seed_prompts(apps, schema_editor):
    # The v1 catalog is immutable and ships alongside this migration.
    from news.ai_prompt_catalog import DEFAULTS
    Prompt = apps.get_model("news", "AIPrompt")
    Revision = apps.get_model("news", "AIPromptRevision")
    alias = schema_editor.connection.alias
    for key, definition in DEFAULTS.items():
        prompt, created = Prompt.objects.using(alias).get_or_create(operation_key=key, defaults={
            **{name: value for name, value in definition.items() if name != "operation_key"},
            "original_system_prompt": definition["system_prompt"],
            "original_user_template": definition["user_template"],
            "original_model_name": definition["model_name"],
        })
        if created:
            Revision.objects.using(alias).create(prompt=prompt, version=1,
                system_prompt=prompt.system_prompt, user_template=prompt.user_template,
                model_name=prompt.model_name, action="seed")


class Migration(migrations.Migration):
    dependencies = [("news", "0029_ai_prompt_settings")]
    operations = [migrations.RunPython(seed_prompts, migrations.RunPython.noop)]
