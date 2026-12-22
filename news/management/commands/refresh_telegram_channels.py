import time
from django.conf import settings
from django.core.management.base import BaseCommand
from news.telegram import run_telegram_refresh


class Command(BaseCommand):
    help = "Читати Telegram-канали; --loop повторює читання кожні 10 хвилин."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")

    def handle(self, *args, **options):
        while True:
            result = run_telegram_refresh()
            self.stdout.write(result["message"])
            if not options["loop"]:
                return
            time.sleep(max(1, settings.NEWS_RSS_AUTO_REFRESH_INTERVAL_SECONDS))
