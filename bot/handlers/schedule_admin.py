"""Админ-панель: рабочее расписание (график по дням недели, исключения по датам, перерывы)
и просмотр занятости. Доступно только ADMIN_ID.

Изменение расписания не трогает уже созданные записи — они остаются как есть.
"""
import logging
from datetime import date, datetime, timedelta

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import keyboards as kb
from bot.config import Settings
from bot.db import Database, ScheduleError
from bot.filters import IsAdmin
from bot.schedule import DAYS_AHEAD, fmt_min, parse_date, parse_range, to_min
from bot.states import ScheduleForm
from bot.utils import STATUS_LABEL, WEEKDAYS_FULL, esc, fmt_date, fmt_duration, fmt_id, reply, show

log = logging.getLogger(__name__)
router = Router(name="schedule_admin")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

RANGE_HINT = "Не получилось распознать время. Пример: 10:00-19:00"
PICK_DAYS = 28


def _today(settings: Settings) -> date:
    return datetime.now(settings.tz).date()


def _wd_name(wd: int) -> str:
    return WEEKDAYS_FULL[wd].capitalize()


def _breaks_text(breaks: list[dict]) -> str:
    return "\n".join(f"☕ Перерыв {b['start']}–{b['end']}" for b in breaks)


# ---------- меню ----------

@router.callback_query(F.data == "sch:menu")
async def menu(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, "🗓 <b>Расписание</b>\n\nГрафик работы, закрытые и особые даты, перерывы.\n"
                   "<i>Уже созданные записи при изменениях не трогаются.</i>", kb.sch_menu())


# ---------- еженедельный график ----------

async def _show_week(event: CallbackQuery | Message, db: Database) -> None:
    week = await db.get_week()
    lines = []
    for d in week:
        line = f"{_wd_name(d['weekday'])} — " + (f"{d['start']}–{d['end']}" if d["is_working"] else "выходной")
        if d["is_working"] and d["breaks"]:
            line += " (перерыв " + ", ".join(f"{b['start']}–{b['end']}" for b in d["breaks"]) + ")"
        lines.append(line)
    await reply(event, "📆 <b>Еженедельный график</b>\n\n" + "\n".join(lines) +
                "\n\nВыберите день, чтобы изменить.", kb.sch_week(week))


@router.callback_query(F.data == "sch:week")
async def week(cb: CallbackQuery, state: FSMContext, db: Database) -> None:
    await cb.answer()
    await state.clear()
    await _show_week(cb, db)


async def _show_day(event: CallbackQuery | Message, db: Database, wd: int) -> None:
    day = (await db.get_week())[wd]
    head = f"<b>{_wd_name(wd)}</b>\n\n"
    if day["is_working"]:
        text = head + f"Рабочий день: {day['start']}–{day['end']}"
        if day["breaks"]:
            text += "\n" + _breaks_text(day["breaks"])
    else:
        text = head + f"Выходной\n<i>Сохранённые часы: {day['start']}–{day['end']}</i>"
    await reply(event, text, kb.sch_day(wd, day))


@router.callback_query(F.data.regexp(r"^sch:day:[0-6]$"))
async def day(cb: CallbackQuery, state: FSMContext, db: Database) -> None:
    await cb.answer()
    await state.clear()
    await _show_day(cb, db, int(cb.data.split(":")[2]))


@router.callback_query(F.data.regexp(r"^sch:tgl:[0-6]$"))
async def toggle(cb: CallbackQuery, db: Database) -> None:
    wd = int(cb.data.split(":")[2])
    working = await db.toggle_weekday(wd)
    await cb.answer("День стал рабочим" if working else "День стал выходным")
    await _show_day(cb, db, wd)


@router.callback_query(F.data.regexp(r"^sch:hrs:[0-6]$"))
async def ask_week_hours(cb: CallbackQuery, state: FSMContext) -> None:
    wd = int(cb.data.split(":")[2])
    await cb.answer()
    await state.set_state(ScheduleForm.week_hours)
    await state.update_data(wd=wd)
    await show(cb, f"🕐 <b>{_wd_name(wd)}</b>\n\nНапишите часы работы, например: 10:00-19:00",
               kb.cancel_input(f"sch:day:{wd}"))


@router.message(ScheduleForm.week_hours, F.text)
async def got_week_hours(message: Message, state: FSMContext, db: Database) -> None:
    wd = (await state.get_data())["wd"]
    parsed = parse_range(message.text)
    if parsed is None:
        await message.answer(RANGE_HINT)
        return
    await db.set_weekday_hours(wd, *parsed)
    await state.clear()
    await _show_day(message, db, wd)


@router.callback_query(F.data.regexp(r"^sch:brk:[0-6]$"))
async def ask_week_break(cb: CallbackQuery, state: FSMContext) -> None:
    wd = int(cb.data.split(":")[2])
    await cb.answer()
    await state.set_state(ScheduleForm.week_break)
    await state.update_data(wd=wd)
    await show(cb, f"☕ <b>{_wd_name(wd)}: перерыв</b>\n\nНапишите время перерыва, например: 13:00-14:00",
               kb.cancel_input(f"sch:day:{wd}"))


@router.message(ScheduleForm.week_break, F.text)
async def got_week_break(message: Message, state: FSMContext, db: Database) -> None:
    wd = (await state.get_data())["wd"]
    parsed = parse_range(message.text)
    if parsed is None:
        await message.answer(RANGE_HINT)
        return
    try:
        await db.add_break(*parsed, weekday=wd)
    except ScheduleError as e:
        await message.answer(f"{e}\nПопробуйте ещё раз или нажмите «Отмена».")
        return
    await state.clear()
    await _show_day(message, db, wd)


# ---------- исключения по датам ----------

async def _show_exceptions(event: CallbackQuery | Message, db: Database, settings: Settings) -> None:
    items = await db.list_exceptions(_today(settings).isoformat())
    text = "🗓 <b>Исключения по датам</b>\n\nОни важнее обычного графика: можно закрыть день, " \
           "открыть выходной или изменить часы."
    if not items:
        text += "\n\nПока исключений нет."
    await reply(event, text, kb.sch_exceptions(items))


@router.callback_query(F.data == "sch:exc")
async def exceptions(cb: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    await cb.answer()
    await state.clear()
    await _show_exceptions(cb, db, settings)


@router.callback_query(F.data == "sch:exnew")
async def exception_new(cb: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    await cb.answer()
    await state.set_state(ScheduleForm.exc_date)
    today = _today(settings)
    await show(cb, "🗓 <b>Какая дата?</b>\n\nВыберите ниже или напишите сообщением, например 25.12",
               kb.sch_exc_pick([today + timedelta(days=i) for i in range(PICK_DAYS)]))


@router.message(ScheduleForm.exc_date, F.text)
async def got_exception_date(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    day_ = parse_date(message.text, _today(settings))
    if day_ is None:
        await message.answer("Не получилось распознать дату. Пример: 25.12 или 25.12.2026 "
                             "(не раньше сегодня и не дальше года).")
        return
    await state.clear()
    await _show_exc_day(message, db, day_.isoformat())


async def _show_exc_day(event: CallbackQuery | Message, db: Database, iso: str) -> None:
    d = date.fromisoformat(iso)
    exc = await db.get_exception(iso)
    normal = (await db.get_week())[d.weekday()]
    hours = await db.get_day_hours(d)
    booked = len(await db.list_active_on(iso))

    lines = [f"🗓 <b>{fmt_date(iso)}, {WEEKDAYS_FULL[d.weekday()]}</b>", "",
             f"Обычный график: {'выходной' if not normal['is_working'] else normal['start'] + '–' + normal['end']}"]
    if exc is None:
        lines.append("Для этой даты: по обычному графику")
        if hours and hours.breaks:
            lines += [f"☕ Перерыв {fmt_min(s)}–{fmt_min(e)}" for s, e in hours.breaks]
    elif not exc["is_working"]:
        lines.append("Для этой даты: 🚫 закрыто")
    else:
        lines.append(f"Для этой даты: особые часы {exc['start']}–{exc['end']}")
        if exc["breaks"]:
            lines.append(_breaks_text(exc["breaks"]))
    if booked:
        lines += ["", f"Активных записей на эту дату: {booked} — они не изменятся."]
    await reply(event, "\n".join(lines), kb.sch_exc_day(iso, exc, hours is not None))


def _iso(data: str) -> str | None:
    try:
        return date.fromisoformat(data.split(":", 2)[2]).isoformat()
    except ValueError:
        return None


@router.callback_query(F.data.regexp(r"^sch:exd:\d{4}-\d{2}-\d{2}$"))
async def exception_day(cb: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    iso = _iso(cb.data)
    if iso is None or iso < _today(settings).isoformat() and await db.get_exception(iso) is None:
        await cb.answer("Эта дата недоступна", show_alert=True)
        return
    await cb.answer()
    await state.clear()
    await _show_exc_day(cb, db, iso)


@router.callback_query(F.data.regexp(r"^sch:excl:\d{4}-\d{2}-\d{2}$"))
async def exception_close(cb: CallbackQuery, db: Database) -> None:
    iso = _iso(cb.data)
    if iso is None:
        await cb.answer()
        return
    await db.close_date(iso)
    await cb.answer("Дата закрыта")
    await _show_exc_day(cb, db, iso)


@router.callback_query(F.data.regexp(r"^sch:exdel:\d{4}-\d{2}-\d{2}$"))
async def exception_delete(cb: CallbackQuery, db: Database) -> None:
    iso = _iso(cb.data)
    if iso is None:
        await cb.answer()
        return
    await db.delete_exception(iso)
    await cb.answer("Возвращён обычный график")
    await _show_exc_day(cb, db, iso)


@router.callback_query(F.data.regexp(r"^sch:exh:\d{4}-\d{2}-\d{2}$"))
async def ask_exception_hours(cb: CallbackQuery, state: FSMContext) -> None:
    iso = _iso(cb.data)
    if iso is None:
        await cb.answer()
        return
    await cb.answer()
    await state.set_state(ScheduleForm.exc_hours)
    await state.update_data(date=iso)
    await show(cb, f"🕐 <b>{fmt_date(iso)}</b>\n\nНапишите часы работы на эту дату, например: 11:00-16:00\n"
                   "<i>Если день обычно выходной, он станет рабочим только на эту дату.</i>",
               kb.cancel_input(f"sch:exd:{iso}"))


@router.message(ScheduleForm.exc_hours, F.text)
async def got_exception_hours(message: Message, state: FSMContext, db: Database) -> None:
    iso = (await state.get_data())["date"]
    parsed = parse_range(message.text)
    if parsed is None:
        await message.answer(RANGE_HINT)
        return
    await db.set_date_hours(iso, *parsed)
    await state.clear()
    await _show_exc_day(message, db, iso)


@router.callback_query(F.data.regexp(r"^sch:exb:\d{4}-\d{2}-\d{2}$"))
async def ask_exception_break(cb: CallbackQuery, state: FSMContext) -> None:
    iso = _iso(cb.data)
    if iso is None:
        await cb.answer()
        return
    await cb.answer()
    await state.set_state(ScheduleForm.exc_break)
    await state.update_data(date=iso)
    await show(cb, f"☕ <b>{fmt_date(iso)}: перерыв</b>\n\nНапишите время перерыва, например: 13:00-14:00",
               kb.cancel_input(f"sch:exd:{iso}"))


@router.message(ScheduleForm.exc_break, F.text)
async def got_exception_break(message: Message, state: FSMContext, db: Database) -> None:
    iso = (await state.get_data())["date"]
    parsed = parse_range(message.text)
    if parsed is None:
        await message.answer(RANGE_HINT)
        return
    try:
        await db.add_break(*parsed, date=iso)
    except ScheduleError as e:
        await message.answer(f"{e}\nПопробуйте ещё раз или нажмите «Отмена».")
        return
    await state.clear()
    await _show_exc_day(message, db, iso)


@router.message(StateFilter(ScheduleForm))
async def wrong_input_type(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте ответ текстом.")


@router.callback_query(F.data.regexp(r"^sch:dbrk:\d+$"))
async def delete_break(cb: CallbackQuery, db: Database) -> None:
    removed = await db.delete_break(int(cb.data.split(":")[2]))
    if removed is None:
        await cb.answer("Перерыв уже удалён", show_alert=True)
        return
    await cb.answer("Перерыв удалён")
    if removed["weekday"] is not None:
        await _show_day(cb, db, removed["weekday"])
    else:
        await _show_exc_day(cb, db, removed["date"])


# ---------- занятость ----------

@router.callback_query(F.data == "occ:menu")
async def occupancy_menu(cb: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    await cb.answer()
    await state.clear()
    today = _today(settings)
    counts = await db.count_active_by_date(today, today + timedelta(days=DAYS_AHEAD - 1))
    days = [(today + timedelta(days=i), counts.get((today + timedelta(days=i)).isoformat(), 0))
            for i in range(DAYS_AHEAD)]
    await show(cb, "📆 <b>Занятость</b>\n\nВыберите дату. Число на кнопке — активные записи и заявки.",
               kb.occ_dates(days))


@router.callback_query(F.data.regexp(r"^occ:day:\d{4}-\d{2}-\d{2}$"))
async def occupancy_day(cb: CallbackQuery, state: FSMContext, db: Database) -> None:
    iso = _iso(cb.data)
    if iso is None:
        await cb.answer()
        return
    await cb.answer()
    await state.clear()
    d = date.fromisoformat(iso)
    hours = await db.get_day_hours(d)
    if hours is None:
        schedule = "выходной"
    else:
        schedule = f"{fmt_min(hours.start)}–{fmt_min(hours.end)}"
        if hours.breaks:
            schedule += " (перерыв " + ", ".join(f"{fmt_min(s)}–{fmt_min(e)}" for s, e in hours.breaks) + ")"
    bookings = await db.list_active_on(iso)
    lines = [f"📆 <b>{fmt_date(iso)}, {WEEKDAYS_FULL[d.weekday()]}</b>", f"Рабочее время: {schedule}", ""]
    if not bookings:
        lines.append("Записей нет — всё свободно 💗")
    for r in bookings:
        minutes = to_min(r["end_time"]) - to_min(r["time"])
        who = esc(r["client_name"]) + (" · вручную" if r["source"] == "manual" else "")
        lines.append(f"<b>{r['time']}–{r['end_time']}</b> · {esc(r['service_name'])} ({fmt_duration(minutes)})\n"
                     f"{who} · {esc(r['phone'])}\n{fmt_id(r['id'])} · {STATUS_LABEL[r['status']]}\n")
    await show(cb, "\n".join(lines).rstrip(), kb.occ_day(bookings, iso))

