from django.core.management.base import BaseCommand, CommandError
from news.telegram import session_lock, TelegramSetupError
from news.telegram_cleanup import cleanup_telegram_news


class Command(BaseCommand):
    help = "Видалити Telegram-дописи та фото через 24 години після збереження."

    def handle(self, *args, **options):
        try:
            with session_lock():
                result = cleanup_telegram_news()
        except TelegramSetupError:
            self.stdout.write("Читання Telegram ще виконується. Очищення повториться наступного запуску.")
            return
        self.stdout.write(f"Видалено дописів: {result['deleted']}. Фото: {result['photos_deleted']}. Помилок: {result['errors']}.")
        if result["errors"]:
            raise CommandError("Частину файлів не вдалося видалити. Наступний запуск повторить очищення.")
