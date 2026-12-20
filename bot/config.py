"""Настройки из переменных окружения (+ локальный .env)."""
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_id: int
    db_path: str
    tz: ZoneInfo


def load_settings() -> Settings:
    # override=False: переменные окружения (Railway) главнее файла .env
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("BOT_TOKEN", "").strip()
    admin_raw = os.getenv("ADMIN_ID", "").strip()

    missing = [n for n, v in (("BOT_TOKEN", token), ("ADMIN_ID", admin_raw)) if not v]
    if missing:
        raise ConfigError(
            f"не заданы обязательные переменные: {', '.join(missing)}. "
            "Скопируйте .env.example в .env и заполните."
        )
    if ":" not in token:
        raise ConfigError("BOT_TOKEN выглядит неверно (ожидается вид 123456:ABC...).")
    if not admin_raw.isdigit() or int(admin_raw) <= 0:
        raise ConfigError("ADMIN_ID должен быть числовым Telegram ID (например 123456789).")

    tz_name = os.getenv("TIMEZONE", "").strip() or "Asia/Yekaterinburg"
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"неизвестный часовой пояс TIMEZONE={tz_name!r}") from e

    db_path = os.getenv("DB_PATH", "").strip() or str(BASE_DIR / "data" / "beautyflow.db")
    return Settings(bot_token=token, admin_id=int(admin_raw), db_path=db_path, tz=tz)
