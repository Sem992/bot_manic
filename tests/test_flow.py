"""Сценарии «клиент → заявка → мастер» без сети: Telegram заменён фиктивной сессией."""
import importlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import DeleteMessage, EditMessageText, SendMessage, SendPhoto
from aiogram.types import Message

from bot.config import Settings
from bot.db import Database
from bot.main import build_dispatcher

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
        if isinstance(method, EditMessageText):
            return True
        return True

    def sent(self, chat_id):
        return [m for m in self.calls if isinstance(m, SendMessage) and m.chat_id == chat_id]

    def edits(self):
        return [m for m in self.calls if isinstance(m, EditMessageText)]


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


def _fresh_routers():
    # aiogram-роутер можно подключить только к одному диспетчеру, а тестов у нас много
    from bot.handlers import admin, booking, common, fallback, works
    for module in (common, admin, works, booking, fallback):
        importlib.reload(module)


@pytest.fixture
async def h(tmp_path):
    _fresh_routers()
    settings = Settings(bot_token="1:x", admin_id=ADMIN, db_path=str(tmp_path / "t.db"), tz=TZ)
    db = Database(settings.db_path)
    await db.connect()
    session = FakeSession()
    bot = Bot("1:x", session=session)
    yield Harness(build_dispatcher(settings, db), bot, session, db)
    await db.close()


async def book(h: Harness, uid=CLIENT, phone="+7 900 123-45-67"):
    tomorrow = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    await h.click(uid, "menu:book")
    await h.click(uid, "book:svc:manicure_gel")
    await h.click(uid, f"book:date:{tomorrow}")
    await h.click(uid, "book:time:15:00")
    await h.text(uid, "Анна")
    await h.text(uid, phone)
    await h.click(uid, "book:confirm")


async def test_start_shows_menu(h):
    await h.text(CLIENT, "/start")
    msg = h.session.sent(CLIENT)[-1]
    assert "Добро пожаловать в Nail Studio" in msg.text
    assert "Админ-панель" not in str(msg.reply_markup)


async def test_full_booking_flow_notifies_master(h):
    await book(h)
    rows = await h.db.list_requests()
    assert len(rows) == 1
    r = rows[0]
    assert (r["client_tg_id"], r["client_name"], r["phone"], r["time"], r["status"]) == \
        (CLIENT, "Анна", "+79001234567", "15:00", "new")
    assert r["service_name"] == "Маникюр + гель-лак"
    note = h.session.sent(ADMIN)[-1]
    assert "Новая заявка!" in note.text and "#0001" in note.text and "Ожидает подтверждения" in note.text
    assert "req:ok:1" in str(note.reply_markup) and "req:no:1" in str(note.reply_markup)
    assert "#0001" in h.last_edit_text()  # клиент видит номер заявки


async def test_double_confirm_creates_one_request(h):
    await book(h)
    await h.click(CLIENT, "book:confirm")  # повторное нажатие
    assert len(await h.db.list_requests()) == 1


async def test_back_keeps_state_and_cancel_resets(h):
    tomorrow = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure")
    await h.click(CLIENT, f"book:date:{tomorrow}")
    await h.click(CLIENT, "book:time:11:00")
    await h.click(CLIENT, "book:back:time")
    await h.click(CLIENT, "book:time:12:00")
    await h.text(CLIENT, "Анна")
    await h.text(CLIENT, "⬅️ Назад")  # с шага телефона к имени
    await h.text(CLIENT, "Мария")
    await h.text(CLIENT, "89001234567")
    assert "Мария" in h.session.sent(CLIENT)[-1].text and "12:00" in h.session.sent(CLIENT)[-1].text
    await h.click(CLIENT, "book:cancel")
    assert await h.db.list_requests() == []


async def test_invalid_input_rejected(h):
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure")
    await h.click(CLIENT, "book:date:2020-01-01")  # прошедшая дата из «подделанной» кнопки
    assert (await h.state(CLIENT)).endswith(":date")
    await h.click(CLIENT, "book:svc:no_such_service")
    assert await h.db.list_requests() == []


async def test_bad_phone_and_foreign_contact(h):
    tomorrow = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    for step in ("menu:book", "book:svc:removal", f"book:date:{tomorrow}", "book:time:10:00"):
        await h.click(CLIENT, step)
    await h.text(CLIENT, "Анна")
    await h.text(CLIENT, "не телефон")
    await h.contact(CLIENT, "79990000000", owner=999)  # чужой контакт
    assert (await h.state(CLIENT)).endswith(":phone")
    await h.contact(CLIENT, "79001112233")  # свой контакт, номер без «+»
    await h.click(CLIENT, "book:confirm")
    assert (await h.db.list_requests())[0]["phone"] == "+79001112233"


async def test_master_confirms_once_and_client_notified(h):
    await book(h)
    await h.click(ADMIN, "req:ok:1")
    assert (await h.db.get_request(1))["status"] == "confirmed"
    assert any("подтверждена" in m.text for m in h.session.sent(CLIENT))
    n = len(h.session.sent(CLIENT))
    await h.click(ADMIN, "req:no:1")  # повторная обработка
    assert (await h.db.get_request(1))["status"] == "confirmed"
    assert len(h.session.sent(CLIENT)) == n  # клиенту второе уведомление не ушло


async def test_master_rejects(h):
    await book(h)
    await h.click(ADMIN, "req:no:1")
    assert (await h.db.get_request(1))["status"] == "rejected"
    assert any("не может принять" in m.text for m in h.session.sent(CLIENT))


async def test_stranger_cannot_use_admin(h):
    await book(h)
    await h.text(STRANGER, "/admin")
    assert "Админ-панель" not in " ".join(m.text for m in h.session.sent(STRANGER))
    await h.click(STRANGER, "req:ok:1")
    await h.click(STRANGER, "adm:list:all:0")
    assert (await h.db.get_request(1))["status"] == "new"
    assert "Добро пожаловать" in h.last_edit_text()  # кнопки админа для чужого = устаревшая кнопка
    assert not any("Статус:" in m.text or "Админ-панель" in m.text for m in h.session.edits()[-2:])


async def test_admin_panel_lists_and_stats(h):
    await book(h)
    await book(h, uid=CLIENT + 1)
    await h.click(ADMIN, "req:ok:1")
    await h.text(ADMIN, "/admin")
    assert "Новых заявок: 1" in h.session.sent(ADMIN)[-1].text
    await h.click(ADMIN, "adm:stats")
    t = h.last_edit_text()
    assert "Всего заявок: 2" in t and "Новых: 1" in t and "Подтверждено: 1" in t
    await h.click(ADMIN, "adm:list:new:0")
    assert "#0002" in str(h.session.edits()[-1].reply_markup) and "#0001" not in str(h.session.edits()[-1].reply_markup)
    await h.click(ADMIN, "adm:list:all:0")
    assert "#0001" in str(h.session.edits()[-1].reply_markup)
    await h.click(ADMIN, "adm:view:2:new:0")
    assert "Заявка #0002" in h.last_edit_text() and "req:ok:2" in str(h.session.edits()[-1].reply_markup)


async def test_info_sections_and_gallery(h):
    for data, needle in [("menu:services", "Услуги и цены"), ("svc:extension", "2500"),
                         ("menu:about", "Алина"), ("menu:reviews", "не реальные отзывы"),
                         ("menu:contacts", "Республики, 65")]:
        await h.click(CLIENT, data)
        assert needle in h.last_edit_text(), data
    await h.click(CLIENT, "menu:works")
    photos = [m for m in h.session.calls if isinstance(m, SendPhoto)]
    assert photos and "Работа 1 из 4" in photos[-1].caption
    assert "works:1" in str(photos[-1].reply_markup)


async def test_stale_button_returns_to_menu(h):
    await h.click(CLIENT, "book:date:2026-12-25")  # состояния нет (например, после рестарта)
    assert "Добро пожаловать" in h.last_edit_text()
