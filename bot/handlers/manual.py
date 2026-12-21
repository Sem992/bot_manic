"""Ручное добавление записи мастером (клиент пришёл по телефону, лично, из другого мессенджера).

Проходит те же проверки, что и заявка клиента (график, перерывы, длительность услуги,
пересечения — всё внутри db.create_request), но сразу получает статус «Подтверждена».
Клиенту в Telegram ничего не отправляется: его Telegram ID неизвестен.
"""
import logging
from datetime import date, datetime

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import keyboards as kb
from bot.catalog import MASTER_ID, Service, get_service
from bot.config import Settings
from bot.db import Database, SlotUnavailable
from bot.filters import IsAdmin
from bot.states import ManualForm
from bot.utils import TAKEN_TEXT, clean_name, esc, fmt_date, fmt_id, normalize_phone, reply, show

log = logging.getLogger(__name__)
router = Router(name="manual")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

HEAD = "➕ <b>Добавить запись</b>"


def _now(settings: Settings) -> datetime:
    return datetime.now(settings.tz)


def _service(data: dict) -> Service:
    return get_service(data.get("service_id"))  # type: ignore[return-value]  # проверено при выборе


def _with_notice(notice: str, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


# ---------- шаги ----------

async def step_service(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                       db: Database) -> None:
    await state.set_state(ManualForm.service)
    await reply(event, f"{HEAD}\n\nВыберите услугу:", kb.book_services("man"))


async def step_date(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database, notice: str = "") -> None:
    svc = _service(await state.get_data())
    days = list(await db.get_availability(svc.duration_min, _now(settings)))
    await state.set_state(ManualForm.date)
    text = (f"{HEAD}\n<b>{esc(svc.name)}</b>\n\nВыберите дату:" if days
            else f"{HEAD}\n<b>{esc(svc.name)}</b>\n\nСвободных дат нет. Проверьте расписание.")
    await reply(event, _with_notice(notice, text), kb.book_dates(days, "man"))


async def step_time(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database, notice: str = "") -> None:
    data = await state.get_data()
    svc = _service(data)
    slots = (await db.get_availability(svc.duration_min, _now(settings))).get(
        date.fromisoformat(data["date"]), [])
    if not slots:
        await step_date(event, state, settings, db,
                        notice=notice or "На эту дату свободного времени не осталось.")
        return
    await state.set_state(ManualForm.time)
    await reply(event, _with_notice(notice, f"{HEAD}\n<b>{fmt_date(data['date'])}</b>\n\nВыберите свободное время:"),
                kb.book_times(slots, "man"))


async def step_name(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database) -> None:
    await state.set_state(ManualForm.name)
    await reply(event, f"{HEAD}\n\n✍️ Напишите имя клиента:", kb.manual_nav("time"))


async def step_phone(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                     db: Database) -> None:
    await state.set_state(ManualForm.phone)
    await reply(event, f"{HEAD}\n\n📱 Напишите телефон клиента, например +7 900 123-45-67:",
                kb.manual_nav("name"))


async def step_confirm(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                       db: Database) -> None:
    data = await state.get_data()
    svc = _service(data)
    await state.set_state(ManualForm.confirm)
    text = (
        f"{HEAD}\n\nПроверьте запись:\n\n"
        f"Услуга: {esc(svc.name)} · {svc.price} ₽\n"
        f"Дата: {fmt_date(data['date'])}\n"
        f"Время: {data['time']}\n"
        f"Клиент: {esc(data['name'])}\n"
        f"Телефон: {esc(data['phone'])}\n\n"
        "<i>Запись сразу станет подтверждённой и займёт это время. Клиенту уведомление не отправляется.</i>"
    )
    await reply(event, text, kb.manual_confirm())


STEPS = {"service": step_service, "date": step_date, "time": step_time,
         "name": step_name, "phone": step_phone}


# ---------- обработчики ----------

@router.callback_query(F.data == "man:start")
async def start(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    await cb.answer()
    await state.clear()
    await step_service(cb, state, settings, db)


@router.callback_query(F.data.startswith("man:svc:"))
async def pick_service(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    svc = get_service(cb.data.removeprefix("man:svc:"))
    if svc is None:
        await cb.answer("Услуга не найдена", show_alert=True)
        return
    await cb.answer()
    await state.update_data(service_id=svc.id, date=None, time=None)
    await step_date(cb, state, settings, db)


@router.callback_query(ManualForm.date, F.data.startswith("man:date:"))
async def pick_date(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    iso = cb.data.removeprefix("man:date:")
    svc = _service(await state.get_data())
    days = await db.get_availability(svc.duration_min, _now(settings))
    if iso not in {d.isoformat() for d in days}:
        await cb.answer("Эта дата недоступна", show_alert=True)
        await step_date(cb, state, settings, db)
        return
    await cb.answer()
    await state.update_data(date=iso, time=None)
    await step_time(cb, state, settings, db)


@router.callback_query(ManualForm.time, F.data.startswith("man:time:"))
async def pick_time(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    value = cb.data.removeprefix("man:time:")
    data = await state.get_data()
    svc = _service(data)
    slots = (await db.get_availability(svc.duration_min, _now(settings))).get(
        date.fromisoformat(data["date"]), [])
    if value not in slots:
        await cb.answer(TAKEN_TEXT, show_alert=True)
        await step_time(cb, state, settings, db, notice=TAKEN_TEXT)
        return
    await cb.answer()
    await state.update_data(time=value)
    await step_name(cb, state, settings, db)


@router.message(ManualForm.name, F.text)
async def got_name(message: Message, state: FSMContext, settings: Settings, db: Database) -> None:
    name = clean_name(message.text)
    if name is None:
        await message.answer("Имя — буквами, от 2 до 50 символов.")
        return
    await state.update_data(name=name)
    await step_phone(message, state, settings, db)


@router.message(ManualForm.phone, F.text)
async def got_phone(message: Message, state: FSMContext, settings: Settings, db: Database) -> None:
    phone = normalize_phone(message.text)
    if phone is None:
        await message.answer("Не получилось распознать номер. Пример: +7 900 123-45-67")
        return
    await state.update_data(phone=phone)
    await step_confirm(message, state, settings, db)


@router.message(StateFilter(ManualForm.name, ManualForm.phone))
async def wrong_input_type(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте ответ текстом.")


@router.callback_query(StateFilter(ManualForm), F.data.startswith("man:back:"))
async def go_back(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    step = STEPS.get(cb.data.removeprefix("man:back:"))
    await cb.answer()
    if step is not None:
        await step(cb, state, settings, db)


@router.callback_query(F.data == "man:cancel")
async def cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer("Отменено")
    await state.clear()
    await show(cb, "Добавление записи отменено.", kb.admin_menu())


@router.callback_query(ManualForm.confirm, F.data == "man:confirm")
async def confirm(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    data = await state.get_data()
    await state.clear()  # повторное нажатие не создаст вторую запись

    svc = get_service(data.get("service_id"))
    name, phone, iso_date, hhmm = (data.get(k) for k in ("name", "phone", "date", "time"))
    if not (svc and name and phone and iso_date and hhmm):
        await cb.answer("Данные устарели, начнём заново", show_alert=True)
        await step_service(cb, state, settings, db)
        return
    try:
        request_id = await db.create_request(
            client_tg_id=None, client_username=None, client_name=name, phone=phone,
            service_id=svc.id, service_name=svc.name, date=iso_date, time=hhmm,
            duration_min=svc.duration_min, now=_now(settings),
            status="confirmed", source="manual", master_id=MASTER_ID,
        )
    except SlotUnavailable:
        await cb.answer(TAKEN_TEXT, show_alert=True)
        await state.set_data({**data, "time": None})
        await step_time(cb, state, settings, db, notice=TAKEN_TEXT)
        return
    except Exception:
        log.exception("Не удалось сохранить ручную запись")
        await state.set_state(ManualForm.confirm)
        await state.set_data(data)
        await cb.answer("Не удалось создать запись, попробуйте ещё раз", show_alert=True)
        return

    await cb.answer("Запись создана")
    await show(cb, f"✅ <b>Запись {fmt_id(request_id)} создана и подтверждена</b>\n\n"
                   f"{esc(svc.name)}\n{fmt_date(iso_date)}, {hhmm}\nКлиент: {esc(name)}, {esc(phone)}",
               kb.manual_done(iso_date))
