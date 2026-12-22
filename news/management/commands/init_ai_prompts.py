from django.core.management.base import BaseCommand
from news.services.ai_prompts import initialize_prompts


class Command(BaseCommand):
    help = "Додати відсутні початкові промпти без перезаписування наявних."

    def handle(self, *args, **kwargs):
        self.stdout.write("Додано промптів: " + str(initialize_prompts()))
