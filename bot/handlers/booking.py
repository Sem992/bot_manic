"""Сценарий заявки: услуга → дата → время → имя → телефон → подтверждение.

Все выбранные значения лежат в FSM-данных и не теряются при шагах «Назад».
Значения из кнопок (дата, время, услуга) перепроверяются на сервере.
"""
import logging
from datetime import date, datetime

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import keyboards as kb
from bot.catalog import MASTER, MASTER_ID, Service, get_service
from bot.config import Settings
from bot.db import Database, SlotUnavailable
from bot.handlers.common import WELCOME, reset
from bot.states import BookingForm
from bot.utils import (
    TAKEN_TEXT, clean_name, esc, fmt_date, fmt_id, normalize_phone, remove_reply_kb,
    reply, request_text, safe_delete, show,
)

log = logging.getLogger(__name__)
router = Router(name="booking")


def _now(settings: Settings) -> datetime:
    return datetime.now(settings.tz)


def _service(data: dict) -> Service:
    return get_service(data.get("service_id"))  # type: ignore[return-value]  # проверено при выборе


# ---------- шаги (рисуют экран и ставят состояние) ----------

def _with_notice(notice: str, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


async def step_service(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                       db: Database) -> None:
    await state.set_state(BookingForm.service)
    await reply(event, "📅 <b>Запись</b>\n\nВыберите услугу:", kb.book_services())


async def step_date(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database, notice: str = "") -> None:
    svc = _service(await state.get_data())
    days = list(await db.get_availability(svc.duration_min, _now(settings)))
    await state.set_state(BookingForm.date)
    if days:
        text = f"📅 <b>{esc(svc.name)}</b> · {svc.price} ₽\n\nВыберите желаемую дату:"
    else:
        text = (f"📅 <b>{esc(svc.name)}</b>\n\nСвободных дат пока нет 💗\n"
                f"Загляните позже или напишите мастеру: {esc(MASTER.contact)}")
    await reply(event, _with_notice(notice, text), kb.book_dates(days))


async def step_time(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database, notice: str = "") -> None:
    data = await state.get_data()
    svc = _service(data)
    slots = (await db.get_availability(svc.duration_min, _now(settings))).get(
        date.fromisoformat(data["date"]), [])
    if not slots:  # пока клиент выбирал, весь день заняли или закрыли
        await step_date(event, state, settings, db,
                        notice=notice or "На эту дату свободного времени не осталось.")
        return
    await state.set_state(BookingForm.time)
    await reply(event, _with_notice(notice, f"🕐 <b>{fmt_date(data['date'])}</b>\n\nВыберите желаемое время:"),
                kb.book_times(slots))


async def step_name(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                    db: Database) -> None:
    data = await state.get_data()
    suggested = data.get("name")
    if not suggested:
        first = event.from_user.first_name if event.from_user else None
        suggested = clean_name(first) if len(first or "") <= 24 else None
    await state.set_state(BookingForm.name)
    if isinstance(event, Message):  # возврат с шага телефона: убираем reply-клавиатуру
        await remove_reply_kb(event)
    await reply(event, "✍️ <b>Как к вам обращаться?</b>\n\nНапишите имя сообщением:",
                kb.book_name(suggested))


async def step_phone(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                     db: Database) -> None:
    await state.set_state(BookingForm.phone)
    msg = event.message if isinstance(event, CallbackQuery) else event
    if isinstance(event, CallbackQuery):
        await safe_delete(msg)
    await msg.answer(
        "📱 <b>Ваш номер телефона</b>\n\nНажмите кнопку ниже или напишите номер "
        "вручную, например +7 900 123-45-67.",
        reply_markup=kb.book_phone(),
    )


async def step_confirm(event: CallbackQuery | Message, state: FSMContext, settings: Settings,
                       db: Database) -> None:
    data = await state.get_data()
    svc = _service(data)
    await state.set_state(BookingForm.confirm)
    if isinstance(event, Message):  # пришли с шага телефона
        await remove_reply_kb(event)
    text = (
        "📝 <b>Проверьте заявку</b>\n\n"
        f"Услуга: {esc(svc.name)} · {svc.price} ₽\n"
        f"Дата: {fmt_date(data['date'])}\n"
        f"Время: {data['time']}\n"
        f"Имя: {esc(data['name'])}\n"
        f"Телефон: {esc(data['phone'])}\n\n"
        "<i>Это заявка: мастер сам подтвердит удобное время.</i>"
    )
    await reply(event, text, kb.book_confirm())


STEPS = {"service": step_service, "date": step_date, "time": step_time,
         "name": step_name, "phone": step_phone}


# ---------- вход и выбор услуги ----------

@router.callback_query(F.data == "menu:book")
async def book_start(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    await cb.answer()
    await state.clear()
    await step_service(cb, state, settings, db)


@router.callback_query(F.data.startswith("book:svc:"))
async def pick_service(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    svc = get_service(cb.data.removeprefix("book:svc:"))
    if svc is None:
        await cb.answer("Услуга не найдена", show_alert=True)
        return
    await cb.answer()
    await state.update_data(service_id=svc.id, date=None, time=None)
    await step_date(cb, state, settings, db)


# ---------- дата и время ----------

@router.callback_query(BookingForm.date, F.data.startswith("book:date:"))
async def pick_date(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    iso = cb.data.removeprefix("book:date:")
    svc = _service(await state.get_data())
    days = await db.get_availability(svc.duration_min, _now(settings))
    if iso not in {d.isoformat() for d in days}:  # расписание изменилось или день разобрали
        await cb.answer("Эта дата недоступна, выберите другую", show_alert=True)
        await step_date(cb, state, settings, db)
        return
    await cb.answer()
    await state.update_data(date=iso, time=None)
    await step_time(cb, state, settings, db)


@router.callback_query(BookingForm.time, F.data.startswith("book:time:"))
async def pick_time(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    value = cb.data.removeprefix("book:time:")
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


# ---------- имя ----------

@router.callback_query(BookingForm.name, F.data == "book:usename")
async def use_suggested_name(cb: CallbackQuery, state: FSMContext, settings: Settings,
                             db: Database) -> None:
    data = await state.get_data()
    name = data.get("name") or clean_name(cb.from_user.first_name)
    if not name:
        await cb.answer("Напишите имя сообщением", show_alert=True)
        return
    await cb.answer()
    await state.update_data(name=name)
    await step_phone(cb, state, settings, db)


@router.message(BookingForm.name, F.text)
async def got_name(message: Message, state: FSMContext, settings: Settings, db: Database) -> None:
    name = clean_name(message.text)
    if name is None:
        await message.answer("Пожалуйста, напишите имя буквами (от 2 до 50 символов) 💗")
        return
    await state.update_data(name=name)
    await step_phone(message, state, settings, db)


# ---------- телефон ----------

@router.message(BookingForm.phone, F.contact)
async def got_contact(message: Message, state: FSMContext, settings: Settings, db: Database) -> None:
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer("Отправьте, пожалуйста, свой контакт кнопкой ниже "
                             "или впишите номер вручную 💗")
        return
    raw = contact.phone_number
    phone = normalize_phone(raw) or normalize_phone("+" + raw.lstrip("+"))
    if phone is None:
        await message.answer("Не удалось распознать номер. Впишите его вручную, например +7 900 123-45-67")
        return
    await state.update_data(phone=phone)
    await step_confirm(message, state, settings, db)


@router.message(BookingForm.phone, F.text)
async def got_phone_text(message: Message, state: FSMContext, settings: Settings, db: Database) -> None:
    text = message.text.strip()
    if text == kb.BACK_TXT:
        await step_name(message, state, settings, db)
        return
    if text == kb.CANCEL_TXT:
        await reset(message, state)
        await message.answer("Заявка отменена 💗\n\n" + WELCOME,
                             reply_markup=kb.main_menu(message.from_user.id == settings.admin_id))
        return
    phone = normalize_phone(text)
    if phone is None:
        await message.answer("Не получилось распознать номер. Пример: +7 900 123-45-67")
        return
    await state.update_data(phone=phone)
    await step_confirm(message, state, settings, db)


@router.message(StateFilter(BookingForm.name, BookingForm.phone))
async def wrong_input_type(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте ответ текстом 💗")


# ---------- навигация ----------

@router.callback_query(StateFilter(BookingForm), F.data.startswith("book:back:"))
async def go_back(cb: CallbackQuery, state: FSMContext, settings: Settings, db: Database) -> None:
    step = STEPS.get(cb.data.removeprefix("book:back:"))
    if step is None:
        await cb.answer()
        return
    await cb.answer()
    await step(cb, state, settings, db)


@router.callback_query(F.data == "book:cancel")
async def cancel(cb: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    await cb.answer("Заявка отменена")
    await state.clear()
    await show(cb, "Заявка отменена 💗\n\n" + WELCOME,
               kb.main_menu(cb.from_user.id == settings.admin_id))


# ---------- отправка заявки ----------

@router.callback_query(BookingForm.confirm, F.data == "book:confirm")
async def confirm(cb: CallbackQuery, state: FSMContext, settings: Settings,
                  db: Database, bot: Bot) -> None:
    data = await state.get_data()
    # Состояние снимаем сразу: повторное нажатие не создаст вторую заявку.
    await state.clear()

    svc = get_service(data.get("service_id"))
    name, phone, iso_date, hhmm = (data.get(k) for k in ("name", "phone", "date", "time"))
    if not (svc and name and phone and iso_date and hhmm):
        await cb.answer("Данные заявки устарели, начнём заново", show_alert=True)
        await step_service(cb, state, settings, db)
        return

    try:
        # Свободно ли время, проверяется заново внутри транзакции BEGIN IMMEDIATE:
        # две одновременные заявки на один интервал создать нельзя.
        request_id = await db.create_request(
            client_tg_id=cb.from_user.id, client_username=cb.from_user.username,
            client_name=name, phone=phone, service_id=svc.id, service_name=svc.name,
            date=iso_date, time=hhmm, duration_min=svc.duration_min, now=_now(settings),
            master_id=MASTER_ID,
        )
    except SlotUnavailable:
        await cb.answer(TAKEN_TEXT, show_alert=True)
        await state.set_data({**data, "time": None})
        await step_time(cb, state, settings, db, notice=TAKEN_TEXT)
        return
    except Exception:
        log.exception("Не удалось сохранить заявку")
        await state.set_state(BookingForm.confirm)
        await state.set_data(data)
        await cb.answer("Не удалось отправить заявку, попробуйте ещё раз", show_alert=True)
        return

    await cb.answer("Заявка отправлена 💗")
    await show(
        cb,
        f"💗 <b>Заявка {fmt_id(request_id)} отправлена!</b>\n\n"
        f"{esc(svc.name)}\n{fmt_date(iso_date)}, {hhmm}\n\n"
        "Мастер свяжется с вами и подтвердит время. "
        "Пока это заявка, а не подтверждённая запись.",
        kb.after_booking(),
    )

    request = await db.get_request(request_id)
    try:
        await bot.send_message(
            settings.admin_id,
            request_text(request, "💗 <b>Новая заявка!</b>"),
            reply_markup=kb.request_actions(request_id, "new"),
        )
    except Exception:
        # Заявка уже сохранена и видна в админ-панели; клиенту об этом знать не нужно.
        log.exception("Не удалось отправить уведомление мастеру (заявка %s)", request_id)
