import asyncio
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bot.config import ConfigError, load_settings
from bot.db import Database
from bot.schedule import DayHours, free_starts
from bot.utils import clean_name, normalize_phone

TZ = ZoneInfo("Asia/Yekaterinburg")


@pytest.mark.parametrize("raw,expected", [
    ("+7 900 123-45-67", "+79001234567"),
    ("8 (900) 123-45-67", "+79001234567"),
    ("9001234567", "+79001234567"),
    ("+380501234567", "+380501234567"),
    ("123", None),
    ("abc", None),
    ("+7900'; DROP TABLE requests;--", None),
    ("", None),
    (None, None),
])
def test_phone(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("  Анна  ", "Анна"),
    ("Анна-Мария", "Анна-Мария"),
    ("Anna   Lee", "Anna Lee"),
    ("А", None),
    ("123", None),
    ("<b>Анна</b>", None),
    ("а" * 51, None),
    (None, None),
])
def test_name(raw, expected):
    assert clean_name(raw) == expected


DEFAULT_HOURS = DayHours(10 * 60, 20 * 60)  # стартовый график: 10:00–20:00


def test_time_slots_respect_schedule_and_duration():
    now = datetime(2026, 12, 20, 12, 30, tzinfo=TZ)
    tomorrow = date(2026, 12, 21)
    assert free_starts(DEFAULT_HOURS, 60, [], tomorrow, now)[0] == "10:00"
    assert free_starts(DEFAULT_HOURS, 60, [], tomorrow, now)[-1] == "19:00"
    assert free_starts(DEFAULT_HOURS, 180, [], tomorrow, now)[-1] == "17:00"  # 17:00 + 3 ч = закрытие
    assert free_starts(DEFAULT_HOURS, 60, [], date(2026, 12, 20), now) == [
        "13:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00"]


async def test_today_dropped_when_too_late(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    await db.connect()
    days = list(await db.get_availability(60, datetime(2026, 12, 20, 19, 30, tzinfo=TZ)))
    assert date(2026, 12, 20) not in days and len(days) == 13
    await db.close()


def test_config_requires_variables(monkeypatch, tmp_path):
    monkeypatch.setattr("bot.config.BASE_DIR", tmp_path)  # нет .env
    for var in ("BOT_TOKEN", "ADMIN_ID"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ConfigError, match="BOT_TOKEN, ADMIN_ID"):
        load_settings()
    monkeypatch.setenv("BOT_TOKEN", "123:abc")
    monkeypatch.setenv("ADMIN_ID", "not-a-number")
    with pytest.raises(ConfigError, match="ADMIN_ID"):
        load_settings()
    monkeypatch.setenv("ADMIN_ID", "42")
    s = load_settings()
    assert s.admin_id == 42 and s.db_path.endswith("beautyflow.db")


async def test_db_created_and_status_race(tmp_path):
    path = tmp_path / "sub" / "t.db"  # вложенной папки ещё нет
    db = Database(str(path))
    await db.connect()
    assert path.exists()
    day = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    rid = await db.create_request(
        client_tg_id=1, client_username=None, client_name="Анна", phone="+79001234567",
        service_id="manicure", service_name="Маникюр без покрытия", date=day, time="15:00",
        duration_min=60, now=datetime.now(TZ))
    assert rid == 1
    # две «одновременные» обработки одной заявки: сработать должна ровно одна
    results = await asyncio.gather(db.set_status_if_new(rid, "confirmed"),
                                   db.set_status_if_new(rid, "rejected"))
    assert sorted(results) == [False, True]
    assert (await db.get_request(rid))["status"] in ("confirmed", "rejected")
    stats = await db.stats()
    assert stats["total"] == 1 and stats["new"] == 0
    with pytest.raises(ValueError):
        await db.list_requests("hacked'; --")
    # чужой мастер не видит заявку
    assert await db.get_request(rid, master_id="other") is None
    await db.close()
