"""Слой доступа к данным (SQLite через aiosqlite).

Весь SQL живёт здесь и только здесь, все значения передаются параметрами.
Для перехода на PostgreSQL достаточно написать класс с теми же методами.
Каждая запись привязана к master_id — задел под нескольких мастеров.

Соединение одно на всё приложение, поэтому каждая запись в базу идёт через
`_tx()`: asyncio.Lock (чтобы транзакции разных корутин не перемешались) +
`BEGIN IMMEDIATE` (чтобы другое соединение или процесс не вклинился между
проверкой занятости и вставкой).
"""
import asyncio
import contextlib
import logging
import shutil
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

import aiosqlite

from bot.catalog import DEFAULT_WORK_END, DEFAULT_WORK_START, MASTER_ID, get_service
from bot.schedule import DAYS_AHEAD, DayHours, Interval, Rules, fmt_min, free_starts, to_min

log = logging.getLogger(__name__)

STATUSES = ("new", "confirmed", "rejected", "cancelled")
ACTIVE = ("new", "confirmed")  # только эти статусы занимают время
SCHEMA_VERSION = 2


class SlotUnavailable(Exception):
    """Выбранное время занято или не входит в график."""


class ScheduleError(Exception):
    """Недопустимое изменение расписания; текст показывается мастеру."""


_REQUESTS_DDL = """
CREATE TABLE requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id       TEXT    NOT NULL DEFAULT 'alina',
    client_tg_id    INTEGER,                      -- NULL: запись добавлена мастером вручную
    client_username TEXT,
    client_name     TEXT    NOT NULL,
    phone           TEXT    NOT NULL,
    service_id      TEXT    NOT NULL,
    service_name    TEXT    NOT NULL,
    date            TEXT    NOT NULL,             -- YYYY-MM-DD
    time            TEXT    NOT NULL,             -- HH:MM, начало
    end_time        TEXT    NOT NULL,             -- HH:MM, конец = начало + длительность услуги
    status          TEXT    NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'confirmed', 'rejected', 'cancelled')),
    source          TEXT    NOT NULL DEFAULT 'bot' CHECK (source IN ('bot', 'manual')),
    created_at      TEXT    NOT NULL,             -- UTC, ISO 8601
    updated_at      TEXT
)"""

_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_requests_master_status ON requests (master_id, status, id)",
    "CREATE INDEX IF NOT EXISTS idx_requests_client ON requests (master_id, client_tg_id)",
    "CREATE INDEX IF NOT EXISTS idx_requests_slot ON requests (master_id, date, status)",
    """CREATE TABLE IF NOT EXISTS schedule_weekly (
        master_id  TEXT    NOT NULL,
        weekday    INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),   -- 0 = понедельник
        is_working INTEGER NOT NULL CHECK (is_working IN (0, 1)),
        start_time TEXT    NOT NULL,
        end_time   TEXT    NOT NULL,
        PRIMARY KEY (master_id, weekday),
        CHECK (start_time < end_time))""",
    # Исключение на дату полностью заменяет еженедельный день (часы и перерывы).
    """CREATE TABLE IF NOT EXISTS schedule_exceptions (
        master_id  TEXT    NOT NULL,
        date       TEXT    NOT NULL,
        is_working INTEGER NOT NULL CHECK (is_working IN (0, 1)),      -- 0 = дата закрыта
        start_time TEXT,
        end_time   TEXT,
        PRIMARY KEY (master_id, date),
        CHECK (is_working = 0 OR (start_time IS NOT NULL AND end_time IS NOT NULL
                                  AND start_time < end_time)))""",
    # Перерыв принадлежит либо дню недели, либо конкретной дате.
    """CREATE TABLE IF NOT EXISTS schedule_breaks (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        master_id  TEXT NOT NULL,
        weekday    INTEGER,
        date       TEXT,
        start_time TEXT NOT NULL,
        end_time   TEXT NOT NULL,
        CHECK ((weekday IS NULL) <> (date IS NULL)),
        CHECK (start_time < end_time))""",
    "CREATE INDEX IF NOT EXISTS idx_breaks_scope ON schedule_breaks (master_id, weekday, date)",
)

_COPY_V1 = (
    "INSERT INTO requests (id, master_id, client_tg_id, client_username, client_name, phone,"
    " service_id, service_name, date, time, end_time, status, source, created_at, updated_at)"
    " SELECT id, master_id, client_tg_id, client_username, client_name, phone,"
    " service_id, service_name, date, time, time, status, 'bot', created_at, updated_at"
    " FROM requests_old"
)


class Database:
    def __init__(self, path: str):
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    # ---------- соединение и миграции ----------

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: транзакциями управляем сами (BEGIN IMMEDIATE ... COMMIT)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        try:
            await self._migrate()
        except BaseException:
            await self.close()
            raise
        log.info("База данных готова: %s", self.path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            log.info("Соединение с базой закрыто")

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        return self._conn

    @contextlib.asynccontextmanager
    async def _tx(self):
        async with self._lock:
            await self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                await self.conn.execute("COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    await self.conn.rollback()
                raise

    @staticmethod
    async def _one(conn, sql: str, params=()):
        return await (await conn.execute(sql, params)).fetchone()

    @staticmethod
    async def _all(conn, sql: str, params=()):
        return await (await conn.execute(sql, params)).fetchall()

    async def _migrate(self) -> None:
        """Версия схемы хранится в PRAGMA user_version. База не пересоздаётся:
        старая таблица заявок переносится целиком, в одной транзакции."""
        conn = self.conn
        if (await self._one(conn, "PRAGMA user_version"))[0] >= SCHEMA_VERSION:
            return
        legacy = await self._one(
            conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='requests'") is not None
        if legacy:
            backup = f"{self.path}.pre-v{SCHEMA_VERSION}.bak"
            await asyncio.to_thread(shutil.copy2, self.path, backup)
            log.info("Миграция базы до v%s. Копия старой базы: %s", SCHEMA_VERSION, backup)

        async with self._tx():
            if legacy:
                # CHECK по статусам нельзя изменить на месте — пересобираем таблицу.
                await conn.execute("ALTER TABLE requests RENAME TO requests_old")
                await conn.execute("DROP INDEX IF EXISTS idx_requests_master_status")
                await conn.execute("DROP INDEX IF EXISTS idx_requests_client")
            await conn.execute(_REQUESTS_DDL)
            if legacy:
                await conn.execute(_COPY_V1)
                # Старым заявкам считаем конец по длительности услуги из каталога.
                for r in await self._all(conn, "SELECT id, service_id, time FROM requests"):
                    service = get_service(r["service_id"])
                    end = min(to_min(r["time"]) + (service.duration_min if service else 60), 24 * 60 - 1)
                    await conn.execute("UPDATE requests SET end_time = ? WHERE id = ?",
                                       (fmt_min(end), r["id"]))
                await conn.execute("DROP TABLE requests_old")
            for sql in _DDL:
                await conn.execute(sql)
            if await self._one(conn, "SELECT 1 FROM schedule_weekly WHERE master_id = ?",
                               (MASTER_ID,)) is None:
                for weekday in range(7):  # стартовый график = прежний «ежедневно 10:00–20:00»
                    await conn.execute(
                        "INSERT INTO schedule_weekly (master_id, weekday, is_working, start_time, end_time)"
                        " VALUES (?, ?, 1, ?, ?)",
                        (MASTER_ID, weekday, DEFAULT_WORK_START, DEFAULT_WORK_END))
            await conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # ---------- правила расписания и занятость ----------

    async def _load(self, conn, d_from: Date, d_to: Date, master_id: str
                    ) -> tuple[Rules, dict[str, list[Interval]]]:
        """Правила и занятое время за период — одним местом и для показа, и для проверки в транзакции."""
        first, last = d_from.isoformat(), d_to.isoformat()
        weekly_breaks: dict[int, list[Interval]] = {}
        exc_breaks: dict[str, list[Interval]] = {}
        for r in await self._all(
                conn, "SELECT weekday, date, start_time, end_time FROM schedule_breaks"
                      " WHERE master_id = ? AND (weekday IS NOT NULL OR date BETWEEN ? AND ?)",
                (master_id, first, last)):
            target = weekly_breaks.setdefault(r["weekday"], []) if r["weekday"] is not None \
                else exc_breaks.setdefault(r["date"], [])
            target.append((to_min(r["start_time"]), to_min(r["end_time"])))

        weekly: dict[int, DayHours | None] = {}
        for r in await self._all(
                conn, "SELECT weekday, is_working, start_time, end_time FROM schedule_weekly"
                      " WHERE master_id = ?", (master_id,)):
            weekly[r["weekday"]] = DayHours(
                to_min(r["start_time"]), to_min(r["end_time"]),
                tuple(weekly_breaks.get(r["weekday"], ()))) if r["is_working"] else None

        exceptions: dict[str, DayHours | None] = {}
        for r in await self._all(
                conn, "SELECT date, is_working, start_time, end_time FROM schedule_exceptions"
                      " WHERE master_id = ? AND date BETWEEN ? AND ?", (master_id, first, last)):
            exceptions[r["date"]] = DayHours(
                to_min(r["start_time"]), to_min(r["end_time"]),
                tuple(exc_breaks.get(r["date"], ()))) if r["is_working"] else None

        busy: dict[str, list[Interval]] = {}
        for r in await self._all(
                conn, "SELECT date, time, end_time FROM requests WHERE master_id = ?"
                      " AND date BETWEEN ? AND ? AND status IN ('new', 'confirmed')",
                (master_id, first, last)):
            busy.setdefault(r["date"], []).append((to_min(r["time"]), to_min(r["end_time"])))
        return Rules(weekly, exceptions), busy

    async def get_availability(self, duration_min: int, now: datetime,
                               master_id: str = MASTER_ID) -> dict[Date, list[str]]:
        """Дата -> свободное время начала, только для дат, где оно есть."""
        today = now.date()
        async with self._lock:
            rules, busy = await self._load(self.conn, today, today + timedelta(days=DAYS_AHEAD - 1),
                                           master_id)
        result = {}
        for i in range(DAYS_AHEAD):
            day = today + timedelta(days=i)
            slots = free_starts(rules.hours(day), duration_min, busy.get(day.isoformat(), ()), day, now)
            if slots:
                result[day] = slots
        return result

    async def get_day_hours(self, day: Date, master_id: str = MASTER_ID) -> DayHours | None:
        async with self._lock:
            rules, _ = await self._load(self.conn, day, day, master_id)
        return rules.hours(day)

    # ---------- заявки ----------

    async def create_request(
        self, *, client_tg_id: int | None, client_username: str | None, client_name: str,
        phone: str, service_id: str, service_name: str, date: str, time: str,
        duration_min: int, now: datetime, status: str = "new", source: str = "bot",
        master_id: str = MASTER_ID,
    ) -> int:
        """Проверка свободного времени и вставка — в одной транзакции BEGIN IMMEDIATE.

        Заявка («new») и подтверждённая запись («confirmed») сразу занимают время.
        Бросает SlotUnavailable, если время занято, в перерыве, вне графика или в прошлом.
        """
        if status not in ACTIVE:
            raise ValueError(f"Недопустимый статус: {status}")
        day = Date.fromisoformat(date)
        end_time = fmt_min(to_min(time) + duration_min)
        async with self._tx() as conn:
            rules, busy = await self._load(conn, day, day, master_id)
            if time not in free_starts(rules.hours(day), duration_min, busy.get(date, ()), day, now):
                raise SlotUnavailable(f"{date} {time}")
            cur = await conn.execute(
                "INSERT INTO requests (master_id, client_tg_id, client_username, client_name,"
                " phone, service_id, service_name, date, time, end_time, status, source, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (master_id, client_tg_id, client_username, client_name, phone, service_id,
                 service_name, date, time, end_time, status, source,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")))
            return cur.lastrowid

    async def get_request(self, request_id: int, master_id: str = MASTER_ID) -> dict | None:
        async with self._lock:
            row = await self._one(self.conn, "SELECT * FROM requests WHERE id = ? AND master_id = ?",
                                  (request_id, master_id))
        return dict(row) if row else None

    async def _set_status(self, request_id: int, status: str, allowed_from: tuple[str, ...],
                          master_id: str) -> bool:
        marks = ", ".join("?" * len(allowed_from))
        async with self._tx() as conn:
            cur = await conn.execute(
                f"UPDATE requests SET status = ?, updated_at = ?"
                f" WHERE id = ? AND master_id = ? AND status IN ({marks})",
                (status, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 request_id, master_id, *allowed_from))
            return cur.rowcount == 1

    async def set_status_if_new(self, request_id: int, status: str,
                                master_id: str = MASTER_ID) -> bool:
        """Атомарно меняет статус только у заявки в статусе 'new'.

        Возвращает False, если заявку уже обработали (защита от повторной обработки).
        """
        if status not in ("confirmed", "rejected"):
            raise ValueError(f"Недопустимый статус: {status}")
        return await self._set_status(request_id, status, ("new",), master_id)

    async def cancel_request(self, request_id: int, master_id: str = MASTER_ID) -> bool:
        """Отмена заявки или подтверждённой записи: время освобождается."""
        return await self._set_status(request_id, "cancelled", ACTIVE, master_id)

    async def list_requests(self, status: str | None = None, limit: int = 5, offset: int = 0,
                            master_id: str = MASTER_ID) -> list[dict]:
        if status is not None and status not in STATUSES:
            raise ValueError(f"Недопустимый статус: {status}")
        sql = "SELECT * FROM requests WHERE master_id = ?"
        params: list = [master_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        async with self._lock:
            return [dict(r) for r in await self._all(self.conn, sql, params)]

    async def list_active_on(self, date: str, master_id: str = MASTER_ID) -> list[dict]:
        async with self._lock:
            rows = await self._all(
                self.conn, "SELECT * FROM requests WHERE master_id = ? AND date = ?"
                           " AND status IN ('new', 'confirmed') ORDER BY time, id", (master_id, date))
        return [dict(r) for r in rows]

    async def count_active_by_date(self, first: Date, last: Date,
                                   master_id: str = MASTER_ID) -> dict[str, int]:
        async with self._lock:
            rows = await self._all(
                self.conn, "SELECT date, COUNT(*) AS n FROM requests WHERE master_id = ?"
                           " AND date BETWEEN ? AND ? AND status IN ('new', 'confirmed') GROUP BY date",
                (master_id, first.isoformat(), last.isoformat()))
        return {r["date"]: r["n"] for r in rows}

    async def stats(self, master_id: str = MASTER_ID) -> dict[str, int]:
        async with self._lock:
            rows = await self._all(
                self.conn, "SELECT status, COUNT(*) AS n FROM requests WHERE master_id = ? GROUP BY status",
                (master_id,))
        by_status = {r["status"]: r["n"] for r in rows}
        result = {s: by_status.get(s, 0) for s in STATUSES}
        result["total"] = sum(result.values())
        return result

    # ---------- еженедельный график ----------

    async def get_week(self, master_id: str = MASTER_ID) -> list[dict]:
        """7 дней: {weekday, is_working, start, end, breaks: [{id, start, end}]}."""
        async with self._lock:
            days = await self._all(
                self.conn, "SELECT weekday, is_working, start_time, end_time FROM schedule_weekly"
                           " WHERE master_id = ? ORDER BY weekday", (master_id,))
            breaks = await self._all(
                self.conn, "SELECT id, weekday, start_time, end_time FROM schedule_breaks"
                           " WHERE master_id = ? AND weekday IS NOT NULL ORDER BY start_time", (master_id,))
        return [{
            "weekday": d["weekday"], "is_working": bool(d["is_working"]),
            "start": d["start_time"], "end": d["end_time"],
            "breaks": [{"id": b["id"], "start": b["start_time"], "end": b["end_time"]}
                       for b in breaks if b["weekday"] == d["weekday"]],
        } for d in days]

    async def toggle_weekday(self, weekday: int, master_id: str = MASTER_ID) -> bool:
        """Включает/выключает день недели; часы и перерывы сохраняются. Возвращает новое состояние."""
        async with self._tx() as conn:
            await conn.execute(
                "UPDATE schedule_weekly SET is_working = 1 - is_working WHERE master_id = ? AND weekday = ?",
                (master_id, weekday))
            row = await self._one(conn, "SELECT is_working FROM schedule_weekly"
                                        " WHERE master_id = ? AND weekday = ?", (master_id, weekday))
        return bool(row["is_working"])

    async def set_weekday_hours(self, weekday: int, start: str, end: str,
                                master_id: str = MASTER_ID) -> None:
        """Задаёт часы дня недели и делает его рабочим."""
        if to_min(start) >= to_min(end):
            raise ScheduleError("Конец рабочего дня должен быть позже начала.")
        async with self._tx() as conn:
            await conn.execute(
                "UPDATE schedule_weekly SET is_working = 1, start_time = ?, end_time = ?"
                " WHERE master_id = ? AND weekday = ?", (start, end, master_id, weekday))

    # ---------- исключения по датам ----------

    async def get_exception(self, date: str, master_id: str = MASTER_ID) -> dict | None:
        """{date, is_working, start, end, breaks} или None, если на дату действует обычный график."""
        async with self._lock:
            row = await self._one(self.conn, "SELECT * FROM schedule_exceptions"
                                             " WHERE master_id = ? AND date = ?", (master_id, date))
            if row is None:
                return None
            breaks = await self._all(
                self.conn, "SELECT id, start_time, end_time FROM schedule_breaks"
                           " WHERE master_id = ? AND date = ? ORDER BY start_time", (master_id, date))
        return {"date": date, "is_working": bool(row["is_working"]),
                "start": row["start_time"], "end": row["end_time"],
                "breaks": [{"id": b["id"], "start": b["start_time"], "end": b["end_time"]} for b in breaks]}

    async def list_exceptions(self, from_date: str, master_id: str = MASTER_ID) -> list[dict]:
        async with self._lock:
            rows = await self._all(
                self.conn, "SELECT date, is_working, start_time, end_time FROM schedule_exceptions"
                           " WHERE master_id = ? AND date >= ? ORDER BY date", (master_id, from_date))
        return [{"date": r["date"], "is_working": bool(r["is_working"]),
                 "start": r["start_time"], "end": r["end_time"]} for r in rows]

    @staticmethod
    async def _open_exception(conn, master_id: str, date: str, start: str, end: str,
                              copy_weekly_breaks: bool) -> None:
        await conn.execute(
            "INSERT INTO schedule_exceptions (master_id, date, is_working, start_time, end_time)"
            " VALUES (?, ?, 1, ?, ?)", (master_id, date, start, end))
        if copy_weekly_breaks:  # исключение заменяет день целиком, поэтому перерывы копируем
            await conn.execute(
                "INSERT INTO schedule_breaks (master_id, date, start_time, end_time)"
                " SELECT master_id, ?, start_time, end_time FROM schedule_breaks"
                " WHERE master_id = ? AND weekday = ?",
                (date, master_id, Date.fromisoformat(date).weekday()))

    async def close_date(self, date: str, master_id: str = MASTER_ID) -> None:
        async with self._tx() as conn:
            await conn.execute("DELETE FROM schedule_breaks WHERE master_id = ? AND date = ?",
                               (master_id, date))
            await conn.execute(
                "INSERT INTO schedule_exceptions (master_id, date, is_working) VALUES (?, ?, 0)"
                " ON CONFLICT (master_id, date) DO UPDATE SET is_working = 0, start_time = NULL,"
                " end_time = NULL", (master_id, date))

    async def set_date_hours(self, date: str, start: str, end: str,
                             master_id: str = MASTER_ID) -> None:
        """Открывает дату (в том числе обычно выходную) или меняет её часы."""
        if to_min(start) >= to_min(end):
            raise ScheduleError("Конец рабочего дня должен быть позже начала.")
        async with self._tx() as conn:
            exc = await self._one(conn, "SELECT 1 FROM schedule_exceptions"
                                        " WHERE master_id = ? AND date = ?", (master_id, date))
            if exc is None:
                weekly = await self._one(
                    conn, "SELECT is_working FROM schedule_weekly WHERE master_id = ? AND weekday = ?",
                    (master_id, Date.fromisoformat(date).weekday()))
                await self._open_exception(conn, master_id, date, start, end,
                                           copy_weekly_breaks=bool(weekly and weekly["is_working"]))
            else:
                await conn.execute(
                    "UPDATE schedule_exceptions SET is_working = 1, start_time = ?, end_time = ?"
                    " WHERE master_id = ? AND date = ?", (start, end, master_id, date))

    async def delete_exception(self, date: str, master_id: str = MASTER_ID) -> None:
        async with self._tx() as conn:
            await conn.execute("DELETE FROM schedule_breaks WHERE master_id = ? AND date = ?",
                               (master_id, date))
            await conn.execute("DELETE FROM schedule_exceptions WHERE master_id = ? AND date = ?",
                               (master_id, date))

    # ---------- перерывы ----------

    async def add_break(self, start: str, end: str, *, weekday: int | None = None,
                        date: str | None = None, master_id: str = MASTER_ID) -> None:
        """Перерыв для дня недели (weekday) или для конкретной даты (date)."""
        if (weekday is None) == (date is None):
            raise ValueError("Нужен ровно один из параметров: weekday или date")
        s, e = to_min(start), to_min(end)
        if s >= e:
            raise ScheduleError("Конец перерыва должен быть позже начала.")
        async with self._tx() as conn:
            if date is not None:
                hours = await self._one(conn, "SELECT * FROM schedule_exceptions"
                                              " WHERE master_id = ? AND date = ?", (master_id, date))
                if hours is None:  # материализуем обычный день в исключение и правим уже его
                    weekly = await self._one(
                        conn, "SELECT * FROM schedule_weekly WHERE master_id = ? AND weekday = ?",
                        (master_id, Date.fromisoformat(date).weekday()))
                    if not weekly or not weekly["is_working"]:
                        raise ScheduleError("Эта дата сейчас выходная. Сначала откройте её и задайте часы.")
                    await self._open_exception(conn, master_id, date, weekly["start_time"],
                                               weekly["end_time"], copy_weekly_breaks=True)
                    hours = weekly
                scope, value = "date", date
            else:
                hours = await self._one(conn, "SELECT * FROM schedule_weekly"
                                              " WHERE master_id = ? AND weekday = ?", (master_id, weekday))
                scope, value = "weekday", weekday
            if not hours["is_working"]:
                raise ScheduleError("В выходной день перерыв не нужен. Сначала сделайте день рабочим.")
            if not (to_min(hours["start_time"]) <= s and e <= to_min(hours["end_time"])):
                raise ScheduleError(f"Перерыв должен быть внутри рабочего времени "
                                    f"({hours['start_time']}–{hours['end_time']}).")
            for b in await self._all(
                    conn, f"SELECT start_time, end_time FROM schedule_breaks"
                          f" WHERE master_id = ? AND {scope} = ?", (master_id, value)):
                if s < to_min(b["end_time"]) and e > to_min(b["start_time"]):
                    raise ScheduleError(f"Перерыв пересекается с уже добавленным "
                                        f"({b['start_time']}–{b['end_time']}).")
            await conn.execute(
                f"INSERT INTO schedule_breaks (master_id, {scope}, start_time, end_time)"
                f" VALUES (?, ?, ?, ?)", (master_id, value, start, end))

    async def delete_break(self, break_id: int, master_id: str = MASTER_ID) -> dict | None:
        """Удаляет перерыв, возвращает его {weekday, date} — чтобы показать нужный экран."""
        async with self._tx() as conn:
            row = await self._one(conn, "SELECT weekday, date FROM schedule_breaks"
                                        " WHERE id = ? AND master_id = ?", (break_id, master_id))
            if row is None:
                return None
            await conn.execute("DELETE FROM schedule_breaks WHERE id = ?", (break_id,))
        return dict(row)
