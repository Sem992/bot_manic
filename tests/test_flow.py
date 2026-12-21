"""Сценарии «клиент → заявка → мастер» без сети: Telegram заменён фиктивной сессией."""
from datetime import datetime, timedelta

from aiogram.methods import SendPhoto

from helpers import ADMIN, CLIENT, STRANGER, TZ, book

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
    await book(h, uid=CLIENT + 1, time="17:00")  # 15:00 уже занято первой заявкой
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
