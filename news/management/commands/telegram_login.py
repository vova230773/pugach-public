import asyncio
from getpass import getpass
from django.core.management.base import BaseCommand, CommandError
from news.telegram import make_client, session_lock, TelegramSetupError


class Command(BaseCommand):
    help = "Одноразовий вхід у Telegram для читання каналів."

    def handle(self, *args, **options):
        async def login():
            client = make_client()
            try:
                await client.start(phone=lambda: input("Номер телефону (+380…): "),
                                   code_callback=lambda: getpass("Код із Telegram: "),
                                   password=lambda: getpass("Пароль двоетапної перевірки: "))
            finally:
                await client.disconnect()
        try:
            with session_lock():
                asyncio.run(login())
        except (TelegramSetupError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS("Telegram авторизовано. Можна оновлювати канали."))
