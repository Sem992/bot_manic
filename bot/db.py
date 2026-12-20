"""Слой доступа к данным (SQLite через aiosqlite).

Весь SQL живёт здесь и только здесь, все значения передаются параметрами.
Для перехода на PostgreSQL достаточно написать класс с теми же методами.
Каждая заявка привязана к master_id — задел под нескольких мастеров.
"""
import logging
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from bot.catalog import MASTER_ID

log = logging.getLogger(__name__)

STATUSES = ("new", "confirmed", "rejected")

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    master_id       TEXT    NOT NULL DEFAULT 'alina',
    client_tg_id    INTEGER NOT NULL,
    client_username TEXT,
    client_name     TEXT    NOT NULL,
    phone           TEXT    NOT NULL,
    service_id      TEXT    NOT NULL,
    service_name    TEXT    NOT NULL,
    date            TEXT    NOT NULL,   -- YYYY-MM-DD
    time            TEXT    NOT NULL,   -- HH:MM
    status          TEXT    NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'confirmed', 'rejected')),
    created_at      TEXT    NOT NULL,   -- UTC, ISO 8601
    updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_requests_master_status ON requests (master_id, status, id);
CREATE INDEX IF NOT EXISTS idx_requests_client ON requests (master_id, client_tg_id);
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()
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

    async def create_request(
        self, *, client_tg_id: int, client_username: str | None, client_name: str,
        phone: str, service_id: str, service_name: str, date: str, time: str,
        master_id: str = MASTER_ID,
    ) -> int:
        cur = await self.conn.execute(
            "INSERT INTO requests (master_id, client_tg_id, client_username, client_name,"
            " phone, service_id, service_name, date, time, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)",
            (master_id, client_tg_id, client_username, client_name, phone, service_id,
             service_name, date, time, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        await self.conn.commit()
        return cur.lastrowid

    async def get_request(self, request_id: int, master_id: str = MASTER_ID) -> dict | None:
        cur = await self.conn.execute(
            "SELECT * FROM requests WHERE id = ? AND master_id = ?", (request_id, master_id))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def set_status_if_new(self, request_id: int, status: str,
                                master_id: str = MASTER_ID) -> bool:
        """Атомарно меняет статус только у заявки в статусе 'new'.

        Возвращает False, если заявку уже обработали (защита от повторной обработки).
        """
        if status not in ("confirmed", "rejected"):
            raise ValueError(f"Недопустимый статус: {status}")
        cur = await self.conn.execute(
            "UPDATE requests SET status = ?, updated_at = ?"
            " WHERE id = ? AND master_id = ? AND status = 'new'",
            (status, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             request_id, master_id),
        )
        await self.conn.commit()
        return cur.rowcount == 1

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
        cur = await self.conn.execute(sql, params)
        return [dict(r) for r in await cur.fetchall()]

    async def stats(self, master_id: str = MASTER_ID) -> dict[str, int]:
        cur = await self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM requests WHERE master_id = ? GROUP BY status",
            (master_id,))
        by_status = {r["status"]: r["n"] for r in await cur.fetchall()}
        result = {s: by_status.get(s, 0) for s in STATUSES}
        result["total"] = sum(result.values())
        return result
