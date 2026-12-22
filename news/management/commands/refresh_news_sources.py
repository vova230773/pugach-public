import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from news.services.scheduled_refresh import refresh_scheduled_sources


class Command(BaseCommand):
    help = "Incrementally refresh RSS and/or Telegram news sources."

    def add_arguments(self, parser):
        parser.add_argument("--source", choices=("all", "rss", "telegram"), default="all")
        parser.add_argument("--loop", action="store_true", help="Run continuously.")
        parser.add_argument("--interval", type=int, default=None, help="Loop interval in seconds.")

    def handle(self, *args, **options):
        interval = options["interval"] or getattr(settings, "NEWS_RSS_AUTO_REFRESH_INTERVAL_SECONDS", 600)
        if interval < 1:
            raise CommandError("Interval must be positive.")
        while True:
            failed = self.run_once(options["source"])
            if not options["loop"]:
                if failed:
                    raise CommandError("Scheduled news refresh completed with errors.")
                return
            time.sleep(interval)

    def run_once(self, source="all"):
        results = refresh_scheduled_sources(source)
        for kind, result in results.items():
            self.stdout.write(f"{kind}: {result.get('message', result.get('state', 'unknown'))}")
        return any(result.get("state") == "error" for result in results.values())
