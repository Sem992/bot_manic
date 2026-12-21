"""15. Старая база (первая версия бота) переезжает на новую схему без потери данных."""
import os
import sqlite3
from datetime import datetime, timedelta

import pytest

from bot.db import SCHEMA_VERSION, Database, SlotUnavailable
from helpers import TZ, make_request, tomorrow

# Схема v1 ровно такой, какой её создавала первая версия бота.
V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id       TEXT    NOT NULL DEFAULT 'alina',
    client_tg_id    INTEGER NOT NULL,
    client_username TEXT,
    client_name     TEXT    NOT NULL,
    phone           TEXT    NOT NULL,
    service_id      TEXT    NOT NULL,
    service_name    TEXT    NOT NULL,
    date            TEXT    NOT NULL,
    time            TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'confirmed', 'rejected')),
    created_at      TEXT    NOT NULL,
    updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_requests_master_status ON requests (master_id, status, id);
CREATE INDEX IF NOT EXISTS idx_requests_client ON requests (master_id, client_tg_id);
"""

OLD_ROWS = [  # (tg_id, имя, услуга, дата, время, статус)
    (101, "Анна", "manicure_gel", "2026-12-25", "15:00", "new"),
    (102, "Мария", "extension", "2026-12-25", "12:00", "confirmed"),   # старая база могла хранить пересечения
    (103, "Ольга", "removal", "2026-12-26", "10:00", "rejected"),
    (104, "Вера", "неизвестная_услуга", "2026-12-27", "11:00", "confirmed"),
]


def make_v1_db(path: str) -> None:
    con = sqlite3.connect(path)
    con.executescript(V1_SCHEMA)
    for i, (tg, name, svc, day, time, status) in enumerate(OLD_ROWS, 1):
        con.execute(
            "INSERT INTO requests (client_tg_id, client_username, client_name, phone, service_id,"
            " service_name, date, time, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tg, f"user{tg}", name, f"+7900000000{i}", svc, f"Услуга {svc}", day, time, status,
             f"2026-12-20T0{i}:00:00+00:00", None))
    con.commit()
    con.close()


def raw_rows(path: str) -> list[sqlite3.Row]:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM requests ORDER BY id").fetchall()
    con.close()
    return rows


async def test_15_old_requests_survive_migration(tmp_path):
    path = str(tmp_path / "old.db")
    make_v1_db(path)
    old = [dict(r) for r in raw_rows(path)]

    db = Database(path)
    await db.connect()
    new = {r["id"]: r for r in await db.list_requests(limit=50)}
    assert len(new) == len(old) == 4
    for o in old:                                                   # все старые поля и статусы — как были
        n = new[o["id"]]
        for key in o:
            assert n[key] == o[key], (o["id"], key)
        assert (n["source"], n["master_id"]) == ("bot", "alina")
    # конец записи досчитан по длительности услуги из каталога; неизвестная услуга — 1 час
    assert [(new[i]["time"], new[i]["end_time"]) for i in (1, 2, 3, 4)] == [
        ("15:00", "17:00"), ("12:00", "15:00"), ("10:00", "10:30"), ("11:00", "12:00")]
    assert (await db.stats()) == {"new": 1, "confirmed": 2, "rejected": 1, "cancelled": 0, "total": 4}
    await db.close()

    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert os.path.exists(path + f".pre-v{SCHEMA_VERSION}.bak")        # копия на случай отката
    assert [r["id"] for r in raw_rows(path + f".pre-v{SCHEMA_VERSION}.bak")] == [1, 2, 3, 4]


async def test_migrated_db_works_and_stays_stable_on_restart(tmp_path):
    path = str(tmp_path / "old.db")
    make_v1_db(path)
    db = Database(path)
    await db.connect()
    week = await db.get_week()                                      # график стартует как прежнее «10:00–20:00»
    assert len(week) == 7 and all(d["is_working"] and (d["start"], d["end"]) == ("10:00", "20:00") for d in week)

    await db.set_weekday_hours(0, "11:00", "15:00")                 # мастер изменил график
    new_id = await make_request(db, tomorrow(), "11:00")            # номера продолжаются, база пишется
    assert new_id == 5
    assert await db.cancel_request(1)                               # новый статус «cancelled» разрешён схемой
    await db.close()

    for _ in range(2):                                              # перезапуски: ничего не пересоздаётся
        db = Database(path)
        await db.connect()
        assert len(await db.list_requests(limit=50)) == 5
        assert (await db.get_week())[0]["start"] == "11:00"         # настройки мастера не затёрты стартовыми
        assert (await db.get_request(1))["status"] == "cancelled"
        await db.close()


async def test_migration_failure_rolls_back_and_keeps_old_data(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    make_v1_db(path)
    monkeypatch.setattr("bot.db.fmt_min", lambda m: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        await Database(path).connect()
    monkeypatch.undo()
    con = sqlite3.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 0     # версия не сдвинулась
    assert con.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 4
    assert con.execute("SELECT name FROM sqlite_master WHERE name='requests_old'").fetchone() is None
    con.close()
    db = Database(path)                                              # после исправления миграция проходит
    await db.connect()
    assert len(await db.list_requests(limit=50)) == 4
    await db.close()


async def test_new_empty_db_has_no_backup_and_default_week(tmp_path):
    path = str(tmp_path / "fresh.db")
    db = Database(path)
    await db.connect()
    assert not os.path.exists(path + f".pre-v{SCHEMA_VERSION}.bak")
    assert len(await db.get_week()) == 7
    day = (datetime.now(TZ) + timedelta(days=1)).date()
    await make_request(db, day, "10:00")
    with pytest.raises(SlotUnavailable):
        await make_request(db, day, "10:00")
    await db.close()
