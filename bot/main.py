"""Сборка и запуск бота (long polling)."""
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import Settings, load_settings
from bot.db import Database
from bot.handlers import build_router

log = logging.getLogger("beautyflow")


class RedactSecrets(logging.Filter):
    """Не даёт токену попасть в логи, даже если он окажется в тексте исключения."""

    def __init__(self, secret: str):
        super().__init__()
        self.secret = secret

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secret and self.secret in record.getMessage():
            record.msg = record.getMessage().replace(self.secret, "***")
            record.args = ()
        return True


def setup_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactSecrets(settings.bot_token))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def build_dispatcher(settings: Settings, db: Database) -> Dispatcher:
    # shortcut: FSM в памяти — при перезапуске незаконченные заявки сбрасываются; нужен Redis — позже
    dp = Dispatcher(storage=MemoryStorage())
    dp["settings"] = settings
    dp["db"] = db
    dp.include_router(build_router())
    return dp


async def main() -> None:
    settings = load_settings()  # ConfigError, если нет BOT_TOKEN / ADMIN_ID
    setup_logging(settings)

    db = Database(settings.db_path)
    await db.connect()
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = build_dispatcher(settings, db)
    try:
        me = await bot.get_me()
        log.info("Бот запущен: @%s", me.username)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await db.close()
        log.info("Бот остановлен")
