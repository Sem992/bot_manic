"""Расписание, блокировка времени, защита от двойной записи, ручные записи.
Номера в названиях — пункты из ТЗ (раздел «Тестирование»)."""
import asyncio
from datetime import date, datetime, timedelta

import pytest

from bot.db import Database, ScheduleError, SlotUnavailable
from bot.schedule import DayHours, Rules, fmt_week_compact, free_starts, parse_date, parse_range
from helpers import (
    ADMIN, CLIENT, STRANGER, TZ, book, free, make_request, next_weekday, set_week, tomorrow,
)

MANICURE, MANICURE_GEL, EXTENSION = 60, 120, 180  # длительности услуг из каталога


# ---------- 1–4. рабочие дни, выходные, закрытые и дополнительные даты ----------

async def test_1_client_can_book_on_working_day(h):
    tuesday = next_weekday(1)
    await set_week(h.db, {1: ("10:00", "19:00")})
    await book(h, day=tuesday, time="11:00", service="manicure")
    r = (await h.db.list_requests())[0]
    assert (r["date"], r["time"], r["end_time"], r["status"]) == (tuesday.isoformat(), "11:00", "12:00", "new")


async def test_2_client_cannot_book_on_day_off(h):
    monday = next_weekday(0)
    await set_week(h.db, {1: ("10:00", "19:00")})
    assert monday not in await h.db.get_availability(MANICURE, datetime.now(TZ))
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure")
    assert f"book:date:{monday.isoformat()}" not in str(h.session.edits()[-1].reply_markup)
    await h.click(CLIENT, f"book:date:{monday.isoformat()}")  # подделанная кнопка
    assert "недоступна" in h.session.alerts()[-1]
    assert await h.db.list_requests() == []


async def test_3_client_cannot_book_on_closed_date(h):
    target = tomorrow()
    await h.db.close_date(target.isoformat())
    avail = await h.db.get_availability(MANICURE, datetime.now(TZ))
    assert target not in avail and len(avail) >= 12
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure")
    await h.click(CLIENT, f"book:date:{target.isoformat()}")
    assert await h.db.list_requests() == []


async def test_4_extra_working_day(h):
    sunday = next_weekday(6)
    await set_week(h.db, {0: ("10:00", "19:00")})            # воскресенье обычно выходной
    assert await free(h.db, sunday, MANICURE) == []
    await h.db.set_date_hours(sunday.isoformat(), "12:00", "16:00")
    assert await free(h.db, sunday, MANICURE) == ["12:00", "13:00", "14:00", "15:00"]
    await book(h, day=sunday, time="12:00", service="manicure")
    assert (await h.db.list_requests())[0]["date"] == sunday.isoformat()


async def test_exception_beats_weekly_and_can_change_hours_or_close_one_saturday(h):
    saturday = next_weekday(5)
    await set_week(h.db, {5: ("10:00", "16:00")})
    assert (await free(h.db, saturday, MANICURE))[-1] == "15:00"
    await h.db.set_date_hours(saturday.isoformat(), "12:00", "14:00")      # другие часы на дату
    assert await free(h.db, saturday, MANICURE) == ["12:00", "13:00"]
    await h.db.close_date(saturday.isoformat())                            # эту субботу не принимаю
    assert await free(h.db, saturday, MANICURE) == []
    following = saturday + timedelta(days=7)
    if following <= tomorrow() + timedelta(days=12):
        assert await free(h.db, following, MANICURE)                       # остальные субботы работают
    await h.db.delete_exception(saturday.isoformat())
    assert await free(h.db, saturday, MANICURE)


# ---------- 5. перерывы ----------

async def test_5_break_time_unavailable(h):
    day = tomorrow()
    await h.db.add_break("13:00", "14:00", weekday=day.weekday())
    one = await free(h.db, day, MANICURE)
    assert "13:00" not in one and "12:00" in one and "14:00" in one
    two = await free(h.db, day, MANICURE_GEL)
    assert "12:00" not in two and "13:00" not in two          # 12–14 и 13–15 задевают перерыв
    assert "11:00" in two and "14:00" in two                  # 11–13 и 14–16 — впритык


async def test_break_on_specific_date_only(h):
    day = tomorrow()
    await h.db.add_break("15:00", "16:00", date=day.isoformat())
    assert "15:00" not in await free(h.db, day, MANICURE)
    other = day + timedelta(days=1)
    assert "15:00" in await free(h.db, other, MANICURE)


async def test_break_validation(h):
    wd = tomorrow().weekday()
    await h.db.add_break("13:00", "14:00", weekday=wd)
    for start, end in (("13:30", "14:30"), ("09:00", "10:30"), ("19:30", "21:00")):
        with pytest.raises(ScheduleError):
            await h.db.add_break(start, end, weekday=wd)
    with pytest.raises(ScheduleError):
        await h.db.add_break("15:00", "14:00", weekday=wd)
    await set_week(h.db, {(wd + 1) % 7: ("10:00", "19:00")})
    with pytest.raises(ScheduleError):                         # в выходной перерыв не нужен
        await h.db.add_break("13:00", "14:00", weekday=wd)


async def test_exception_copies_weekly_breaks_then_replaces_them(h):
    day = tomorrow()
    await h.db.add_break("13:00", "14:00", weekday=day.weekday())
    await h.db.set_date_hours(day.isoformat(), "10:00", "18:00")
    exc = await h.db.get_exception(day.isoformat())
    assert [(b["start"], b["end"]) for b in exc["breaks"]] == [("13:00", "14:00")]
    await h.db.delete_break(exc["breaks"][0]["id"])            # на эту дату перерыва нет
    assert "13:00" in await free(h.db, day, MANICURE)
    assert "13:00" not in await free(h.db, day + timedelta(days=7), MANICURE)  # другая неделя — по графику


# ---------- 6–10. блокировка времени ----------

async def test_6_submitted_request_blocks_time_immediately(h):
    day = tomorrow()
    await book(h, day=day, time="15:00", service="manicure_gel")       # 15:00–17:00, статус «ожидает»
    assert (await h.db.list_requests())[0]["status"] == "new"
    slots = await free(h.db, day, MANICURE)
    assert "15:00" not in slots and "16:00" not in slots
    assert "14:00" in slots and "17:00" in slots                        # впритык — можно
    # другой клиент не видит это время и не может выбрать его кнопкой
    await h.click(CLIENT + 1, "menu:book")
    await h.click(CLIENT + 1, "book:svc:manicure")
    await h.click(CLIENT + 1, f"book:date:{day.isoformat()}")
    assert "book:time:15:00" not in str(h.session.edits()[-1].reply_markup)
    await h.click(CLIENT + 1, "book:time:15:00")
    assert "уже заняли" in h.session.alerts()[-1]
    assert len(await h.db.list_requests()) == 1


async def test_7_confirmed_request_keeps_blocking(h):
    day = tomorrow()
    await book(h, day=day, time="15:00")
    await h.click(ADMIN, "req:ok:1")
    assert (await h.db.get_request(1))["status"] == "confirmed"
    assert "15:00" not in await free(h.db, day, MANICURE)


async def test_8_rejected_request_frees_time(h):
    day = tomorrow()
    await book(h, day=day, time="15:00")
    await h.click(ADMIN, "req:no:1")
    slots = await free(h.db, day, MANICURE_GEL)
    assert "15:00" in slots and "16:00" in slots
    await book(h, uid=CLIENT + 1, day=day, time="15:00")               # другой клиент теперь может
    assert len(await h.db.list_requests()) == 2


async def test_9_cancelled_request_frees_time(h):
    day = tomorrow()
    await book(h, day=day, time="15:00")
    await h.click(ADMIN, "req:ok:1")
    await h.click(ADMIN, "req:cx:1")                                   # спрашивает подтверждение
    assert "Отменить запись #0001" in h.last_edit_text()
    assert (await h.db.get_request(1))["status"] == "confirmed"
    await h.click(ADMIN, "req:cxy:1")
    assert (await h.db.get_request(1))["status"] == "cancelled"
    assert "15:00" in await free(h.db, day, MANICURE_GEL)
    assert any("отменена мастером" in m.text for m in h.session.sent(CLIENT))
    await h.click(ADMIN, "req:cxy:1")                                  # повторно — уже обработана
    assert "уже обработана" in h.session.alerts()[-1]
    assert (await h.db.stats())["cancelled"] == 1


async def test_cancel_works_from_db_for_pending_too(h):
    day = tomorrow()
    rid = await make_request(h.db, day, "12:00")
    assert await h.db.cancel_request(rid) is True
    assert await h.db.cancel_request(rid) is False
    assert "12:00" in await free(h.db, day, MANICURE)


async def test_10_three_hour_service_blocks_all_overlapping_slots(h):
    day = tomorrow()
    await make_request(h.db, day, "12:00", "extension")                # 12:00–15:00
    one = await free(h.db, day, MANICURE)
    assert not {"12:00", "13:00", "14:00"} & set(one)
    assert "11:00" in one and "15:00" in one
    two = await free(h.db, day, MANICURE_GEL)
    assert "11:00" not in two and "10:00" in two and "15:00" in two    # 11–13 задевает, 10–12 впритык
    three = await free(h.db, day, EXTENSION)
    assert "9:00" not in three and "15:00" in three and "10:00" not in three  # 10–13 задевает 12:00


async def test_service_must_fit_in_working_day(h):
    day = tomorrow()
    await set_week(h.db, {day.weekday(): ("10:00", "13:00")})
    assert await free(h.db, day, EXTENSION) == ["10:00"]
    assert await free(h.db, day, MANICURE_GEL) == ["10:00", "11:00"]
    with pytest.raises(SlotUnavailable):
        await make_request(h.db, day, "11:00", "extension")


# ---------- 11. одновременные заявки ----------

async def _race(db_a: Database, db_b: Database, day: date, times: tuple[str, str], services=("manicure", "manicure")):
    return await asyncio.gather(
        make_request(db_a, day, times[0], services[0], tg_id=1),
        make_request(db_b, day, times[1], services[1], tg_id=2),
        return_exceptions=True)


def _outcome(results):
    return sorted("ok" if isinstance(r, int) else type(r).__name__ for r in results)


async def test_11_two_requests_same_time_one_connection(h):
    results = await _race(h.db, h.db, tomorrow(), ("15:00", "15:00"))
    assert _outcome(results) == ["SlotUnavailable", "ok"]
    assert len(await h.db.list_requests(limit=10)) == 1


async def test_11_two_requests_same_time_two_connections(h, tmp_path):
    other = Database(h.db.path)                       # второе соединение к тому же файлу
    await other.connect()
    try:
        for i in range(5):                            # повторяем: гонка не должна «иногда» проходить
            day = tomorrow() + timedelta(days=i)
            results = await _race(h.db, other, day, ("15:00", "15:00"))
            assert _outcome(results) == ["SlotUnavailable", "ok"]
        assert len(await h.db.list_requests(limit=50)) == 5
    finally:
        await other.close()


async def test_11_overlapping_not_identical_times_conflict_too(h):
    results = await _race(h.db, h.db, tomorrow(), ("12:00", "13:00"), ("extension", "manicure"))
    assert _outcome(results) == ["SlotUnavailable", "ok"]


async def test_stale_confirm_shows_friendly_message_and_keeps_form(h):
    day = tomorrow()
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure_gel")
    await h.click(CLIENT, f"book:date:{day.isoformat()}")
    await h.click(CLIENT, "book:time:15:00")
    await h.text(CLIENT, "Анна")
    await h.text(CLIENT, "+7 900 123-45-67")              # дошла до подтверждения
    await make_request(h.db, day, "16:00", tg_id=CLIENT + 1)   # пока она заполняла, время заняли
    await h.click(CLIENT, "book:confirm")
    assert "К сожалению, это время уже заняли. Пожалуйста, выберите другое." in h.session.alerts()[-1]
    assert "уже заняли" in h.last_edit_text() and "Выберите желаемое время" in h.last_edit_text()
    assert (await h.state(CLIENT)).endswith(":time")
    assert len(await h.db.list_requests()) == 1
    assert "book:time:15:00" not in str(h.session.edits()[-1].reply_markup)    # 15–17 пересекается с 16:00


async def test_date_vanishes_while_choosing_time(h):
    day = tomorrow()
    await h.click(CLIENT, "menu:book")
    await h.click(CLIENT, "book:svc:manicure")
    await h.click(CLIENT, f"book:date:{day.isoformat()}")
    await h.db.close_date(day.isoformat())                # мастер закрыл дату в этот момент
    await h.click(CLIENT, "book:time:11:00")
    assert "уже заняли" in h.session.alerts()[-1]
    assert (await h.state(CLIENT)).endswith(":date")      # вернули к выбору даты
    assert f"book:date:{day.isoformat()}" not in str(h.session.edits()[-1].reply_markup)


# ---------- 12–13. ручные записи ----------

async def _manual(h, day, time, name="Ирина", phone="8 912 345-67-89", service="manicure_gel"):
    await h.click(ADMIN, "man:start")
    await h.click(ADMIN, f"man:svc:{service}")
    await h.click(ADMIN, f"man:date:{day.isoformat()}")
    await h.click(ADMIN, f"man:time:{time}")
    await h.text(ADMIN, name)
    await h.text(ADMIN, phone)


async def test_12_manual_booking_blocks_time_and_does_not_message_client(h):
    day = tomorrow()
    await _manual(h, day, "15:00")
    assert "Проверьте запись" in h.last_sent_text(ADMIN)
    await h.click(ADMIN, "man:confirm")
    r = (await h.db.list_requests())[0]
    assert (r["status"], r["source"], r["client_tg_id"], r["phone"], r["client_name"]) == \
        ("confirmed", "manual", None, "+79123456789", "Ирина")
    assert (r["time"], r["end_time"]) == ("15:00", "17:00")
    assert "создана и подтверждена" in h.last_edit_text()
    assert "15:00" not in await free(h.db, day, MANICURE)
    assert {m.chat_id for m in h.session.calls if hasattr(m, "chat_id") and hasattr(m, "text")} == {ADMIN}
    # карточка ручной записи открывается без ссылки на клиента
    await h.click(ADMIN, f"occ:view:{r['id']}:{day.isoformat()}")
    assert "добавлена мастером" in h.last_edit_text() and "tg://user" not in h.last_edit_text()


async def test_13_cannot_add_manual_booking_over_existing(h):
    day = tomorrow()
    await make_request(h.db, day, "15:00", "manicure_gel")
    await h.click(ADMIN, "man:start")
    await h.click(ADMIN, "man:svc:manicure")
    await h.click(ADMIN, f"man:date:{day.isoformat()}")
    assert "man:time:15:00" not in str(h.session.edits()[-1].reply_markup)
    await h.click(ADMIN, "man:time:15:00")                              # подделанная кнопка
    assert "уже заняли" in h.session.alerts()[-1]
    with pytest.raises(SlotUnavailable):
        await make_request(h.db, day, "16:00", "manicure", status="confirmed", source="manual", tg_id=None)
    assert len(await h.db.list_requests()) == 1


async def test_13_manual_confirm_after_slot_taken_in_between(h):
    day = tomorrow()
    await _manual(h, day, "15:00")
    await make_request(h.db, day, "15:00", "manicure")                  # клиент успел раньше
    await h.click(ADMIN, "man:confirm")
    assert "уже заняли" in h.session.alerts()[-1]
    assert len(await h.db.list_requests()) == 1
    assert (await h.state(ADMIN)).endswith(":time")


async def test_manual_flow_back_cancel_and_validation(h):
    day = tomorrow()
    await h.click(ADMIN, "man:start")
    await h.click(ADMIN, "man:svc:manicure")
    await h.click(ADMIN, f"man:date:{day.isoformat()}")
    await h.click(ADMIN, "man:time:11:00")
    await h.text(ADMIN, "12345")
    assert "буквами" in h.last_sent_text(ADMIN)
    await h.text(ADMIN, "Ирина")
    await h.text(ADMIN, "не телефон")
    assert "Пример" in h.last_sent_text(ADMIN)
    await h.click(ADMIN, "man:back:name")
    assert (await h.state(ADMIN)).endswith(":name")
    await h.text(ADMIN, "Марина")
    await h.text(ADMIN, "9123456789")
    assert "Марина" in h.last_sent_text(ADMIN)
    await h.click(ADMIN, "man:cancel")
    assert await h.state(ADMIN) is None and await h.db.list_requests() == []


async def test_manual_double_click_creates_one_record(h):
    await _manual(h, tomorrow(), "15:00")
    await h.click(ADMIN, "man:confirm")
    await h.click(ADMIN, "man:confirm")
    assert len(await h.db.list_requests()) == 1


# ---------- 14. изменение расписания не трогает записи ----------

async def test_14_schedule_changes_keep_existing_bookings(h):
    day = tomorrow()
    a = await make_request(h.db, day, "11:00", "manicure_gel")
    b = await make_request(h.db, day, "15:00", "manicure", status="confirmed", tg_id=None, source="manual")
    before = [dict(r) for r in await h.db.list_requests(limit=10)]
    await h.db.close_date(day.isoformat())
    await set_week(h.db, {(day.weekday() + 1) % 7: ("10:00", "11:00")})
    await h.db.set_weekday_hours((day.weekday() + 1) % 7, "10:00", "12:00")
    await h.db.add_break("10:00", "11:00", weekday=(day.weekday() + 1) % 7)
    assert [dict(r) for r in await h.db.list_requests(limit=10)] == before
    assert {(await h.db.get_request(a))["status"], (await h.db.get_request(b))["status"]} == {"new", "confirmed"}
    # закрытая дата с записями: админ видит предупреждение, а записи остаются в «Занятости»
    await h.click(ADMIN, f"sch:exd:{day.isoformat()}")
    assert "Активных записей на эту дату: 2" in h.last_edit_text()
    await h.click(ADMIN, f"occ:day:{day.isoformat()}")
    assert "11:00–13:00" in h.last_edit_text() and "15:00–16:00" in h.last_edit_text()


# ---------- админка: экраны расписания и занятости ----------

async def test_admin_weekly_schedule_editing(h):
    await h.click(ADMIN, "adm:menu")
    markup = str(h.session.edits()[-1].reply_markup)
    for needle in ("adm:requests", "sch:menu", "occ:menu", "man:start"):
        assert needle in markup
    await h.click(ADMIN, "sch:week")
    assert "Понедельник — 10:00–20:00" in h.last_edit_text()
    await h.click(ADMIN, "sch:tgl:0")                                   # понедельник — выходной
    await h.click(ADMIN, "sch:day:1")
    await h.click(ADMIN, "sch:hrs:1")
    await h.text(ADMIN, "позже")
    assert "Пример" in h.last_sent_text(ADMIN)
    await h.text(ADMIN, "10-19")
    await h.click(ADMIN, "sch:brk:1")
    await h.text(ADMIN, "13:00-14:00")
    week = await h.db.get_week()
    assert (week[0]["is_working"], week[1]["start"], week[1]["end"]) == (False, "10:00", "19:00")
    assert [(b["start"], b["end"]) for b in week[1]["breaks"]] == [("13:00", "14:00")]
    await h.click(ADMIN, "sch:brk:1")
    await h.text(ADMIN, "13:30-14:30")
    assert "пересекается" in h.last_sent_text(ADMIN) and (await h.state(ADMIN)).endswith(":week_break")
    await h.click(ADMIN, "sch:day:1")
    await h.click(ADMIN, f"sch:dbrk:{week[1]['breaks'][0]['id']}")
    assert (await h.db.get_week())[1]["breaks"] == []
    # клиентский раздел «Контакты» показывает актуальный график
    await h.click(CLIENT, "menu:contacts")
    assert "Пн: выходной" in h.last_edit_text() and "Вт: 10:00–19:00" in h.last_edit_text()


async def test_admin_exceptions_by_date(h):
    day = tomorrow()
    await h.click(ADMIN, "sch:exc")
    assert "Пока исключений нет" in h.last_edit_text()
    await h.click(ADMIN, "sch:exnew")
    await h.text(ADMIN, "вчера")
    assert "Не получилось" in h.last_sent_text(ADMIN)
    await h.text(ADMIN, day.strftime("%d.%m"))
    assert "по обычному графику" in h.last_sent_text(ADMIN)
    await h.click(ADMIN, f"sch:exh:{day.isoformat()}")
    await h.text(ADMIN, "12:00-15:00")
    assert (await h.db.get_exception(day.isoformat()))["start"] == "12:00"
    await h.click(ADMIN, f"sch:exb:{day.isoformat()}")
    await h.text(ADMIN, "13:00-14:00")
    assert await free(h.db, day, MANICURE) == ["12:00", "14:00"]
    await h.click(ADMIN, f"sch:excl:{day.isoformat()}")
    assert "закрыто" in h.last_edit_text() and await free(h.db, day, MANICURE) == []
    await h.click(ADMIN, f"sch:exdel:{day.isoformat()}")
    assert await h.db.get_exception(day.isoformat()) is None and await free(h.db, day, MANICURE)


async def test_occupancy_overview(h):
    day = tomorrow()
    await make_request(h.db, day, "10:00", "manicure_gel", status="confirmed")
    await make_request(h.db, day, "13:00", "removal")
    await h.click(ADMIN, "occ:menu")
    assert f"occ:day:{day.isoformat()}" in str(h.session.edits()[-1].reply_markup) and "· 2" in str(
        h.session.edits()[-1].reply_markup)
    await h.click(ADMIN, f"occ:day:{day.isoformat()}")
    text = h.last_edit_text()
    for needle in ("10:00–12:00", "Маникюр + гель-лак", "2 ч", "13:00–13:30", "30 мин", "+79001234567",
                   "Подтверждена", "Ожидает подтверждения"):
        assert needle in text, needle


async def test_stranger_cannot_use_new_admin_features(h):
    day = tomorrow()
    for data in ("sch:menu", "sch:tgl:0", f"sch:excl:{day.isoformat()}", "occ:menu",
                 f"occ:day:{day.isoformat()}", "man:start", "req:cx:1", "req:cxy:1"):
        await h.click(STRANGER, data)
    week = await h.db.get_week()
    assert all(d["is_working"] for d in week) and await h.db.get_exception(day.isoformat()) is None
    assert await h.state(STRANGER) is None
    assert not any("Расписание" in m.text or "Занятость" in m.text for m in h.session.edits())


# ---------- чистая логика ----------

def test_parse_range():
    assert parse_range("10-19") == ("10:00", "19:00")
    assert parse_range(" 9:30 – 18:15 ") == ("09:30", "18:15")
    for bad in ("19-10", "10-10", "25-26", "10:60-11:00", "abc", "", None, "10:00"):
        assert parse_range(bad) is None


def test_parse_date():
    today = date(2026, 12, 20)
    assert parse_date("25.12", today) == date(2026, 12, 25)
    assert parse_date("5.1", today) == date(2027, 1, 5)           # без года — ближайшая будущая
    assert parse_date("25/12/26", today) == date(2026, 12, 25)
    assert parse_date("20.12", today) == today
    for bad in ("19.12.2026", "31.02", "abc", "01.01.2030", None):
        assert parse_date(bad, today) is None


def test_rules_exception_has_priority():
    sat = date(2026, 12, 26)
    rules = Rules(weekly={5: DayHours(600, 960), 6: None},
                  exceptions={"2026-12-26": None, "2026-12-27": DayHours(660, 840)})
    assert rules.hours(sat) is None                                # суббота обычно рабочая, но закрыта
    assert rules.hours(date(2026, 12, 27)) == DayHours(660, 840)   # воскресенье обычно выходное, но открыто
    assert rules.hours(date(2027, 1, 2)) == DayHours(600, 960)


def test_free_starts_edges():
    now = datetime(2026, 12, 20, 9, 0, tzinfo=TZ)
    day = date(2026, 12, 21)
    hours = DayHours(600, 1080, ((780, 840),))                     # 10–18, перерыв 13–14
    assert free_starts(hours, 120, [(900, 1020)], day, now) == ["10:00", "11:00"]  # 14–16 занято...
    assert free_starts(None, 60, [], day, now) == []
    assert free_starts(hours, 60, [], date(2026, 12, 19), now) == []               # прошедшая дата


def test_week_compact_text():
    week = [{"weekday": i, "is_working": i in (1, 2, 3, 4), "start": "10:00", "end": "19:00"} for i in range(7)]
    assert fmt_week_compact(week) == "Пн: выходной\nВт–Пт: 10:00–19:00\nСб–Вс: выходной"
