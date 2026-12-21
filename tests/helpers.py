"""Общая обвязка тестов: фиктивный Telegram и «пользователи», которые жмут кнопки и пишут тексты."""
import importlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage, SendPhoto
from aiogram.types import Message

from bot.catalog import get_service
from bot.db import Database

TZ = ZoneInfo("Asia/Yekaterinburg")
ADMIN, CLIENT, STRANGER = 1000, 2000, 3000


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self._mid = 500

    async def close(self): ...
    async def stream_content(self, *a, **k):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage, SendPhoto)):
            self._mid += 1
            return Message.model_validate(
                {"message_id": self._mid, "date": 1766200000, "chat": {"id": method.chat_id, "type": "private"},
                 "text": "x"}, context={"bot": bot})
        return True

    def sent(self, chat_id):
        return [m for m in self.calls if isinstance(m, SendMessage) and m.chat_id == chat_id]

    def edits(self):
        return [m for m in self.calls if isinstance(m, EditMessageText)]

    def alerts(self):
        return [m.text for m in self.calls if isinstance(m, AnswerCallbackQuery) and m.show_alert]


class Harness:
    def __init__(self, dp, bot, session, db):
        self.dp, self.bot, self.session, self.db = dp, bot, session, db
        self._uid = 0

    def _user(self, uid, name="Анна"):
        return {"id": uid, "is_bot": False, "first_name": name, "username": f"user{uid}"}

    def _msg(self, uid, **extra):
        return {"message_id": 1, "date": 1766200000, "chat": {"id": uid, "type": "private"},
                "from": self._user(uid), **extra}

    async def text(self, uid, text):
        self._uid += 1
        await self.dp.feed_raw_update(self.bot, {"update_id": self._uid, "message": self._msg(uid, text=text)})

    async def contact(self, uid, phone, owner=None):
        self._uid += 1
        c = {"phone_number": phone, "first_name": "Анна", "user_id": owner or uid}
        await self.dp.feed_raw_update(self.bot, {"update_id": self._uid, "message": self._msg(uid, contact=c)})

    async def click(self, uid, data):
        self._uid += 1
        cb = {"id": str(self._uid), "from": self._user(uid), "chat_instance": "ci", "data": data,
              "message": {"message_id": 7, "date": 1766200000, "chat": {"id": uid, "type": "private"},
                          "from": {"id": 1, "is_bot": True, "first_name": "bot"}, "text": "menu"}}
        await self.dp.feed_raw_update(self.bot, {"update_id": self._uid, "callback_query": cb})

    async def state(self, uid):
        return await self.dp.storage.get_state(StorageKey(self.bot.id, uid, uid))

    def last_edit_text(self):
        return self.session.edits()[-1].text

    def last_sent_text(self, chat_id):
        return self.session.sent(chat_id)[-1].text


def fresh_routers():
    # aiogram-роутер можно подключить только к одному диспетчеру, а тестов у нас много
    from bot.handlers import admin, booking, common, fallback, manual, schedule_admin, works
    for module in (common, admin, schedule_admin, manual, works, booking, fallback):
        importlib.reload(module)


def tomorrow() -> date:
    return (datetime.now(TZ) + timedelta(days=1)).date()


def next_weekday(weekday: int) -> date:
    """Ближайшая дата с этим днём недели, начиная с завтрашней (сегодняшние часы не мешают тестам)."""
    d = tomorrow()
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return d


async def book(h: Harness, uid=CLIENT, phone="+7 900 123-45-67", *, service="manicure_gel",
               day: date | None = None, time="15:00", name="Анна"):
    """Весь сценарий клиента: услуга → дата → время → имя → телефон → «Отправить заявку»."""
    iso = (day or tomorrow()).isoformat()
    await h.click(uid, "menu:book")
    await h.click(uid, f"book:svc:{service}")
    await h.click(uid, f"book:date:{iso}")
    await h.click(uid, f"book:time:{time}")
    await h.text(uid, name)
    await h.text(uid, phone)
    await h.click(uid, "book:confirm")


async def make_request(db: Database, day: date, time: str, service="manicure", *, status="new",
                       source="bot", tg_id: int | None = CLIENT, name="Анна") -> int:
    """Заявка напрямую в базу (через ту же атомарную проверку, что и в боте)."""
    svc = get_service(service)
    return await db.create_request(
        client_tg_id=tg_id, client_username=None, client_name=name, phone="+79001234567",
        service_id=svc.id, service_name=svc.name, date=day.isoformat(), time=time,
        duration_min=svc.duration_min, now=datetime.now(TZ), status=status, source=source)


async def free(db: Database, day: date, duration_min: int) -> list[str]:
    return (await db.get_availability(duration_min, datetime.now(TZ))).get(day, [])


async def set_week(db: Database, spec: dict[int, tuple[str, str]]) -> None:
    """Рабочие только дни из spec (день недели -> часы), остальные — выходные."""
    for d in await db.get_week():
        wd = d["weekday"]
        if wd in spec:
            await db.set_weekday_hours(wd, *spec[wd])
        elif d["is_working"]:
            await db.toggle_weekday(wd)
