"""Приветствие, главное меню и информационные разделы."""
from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import keyboards as kb
from bot.catalog import MASTER, REVIEWS, get_service
from bot.config import Settings
from bot.db import Database
from bot.schedule import fmt_week_compact
from bot.states import BookingForm
from bot.utils import esc, fmt_duration, remove_reply_kb, show

router = Router(name="common")

WELCOME = (
    "Добро пожаловать в Nail Studio! 💗\n\n"
    "Здесь вы можете познакомиться с моими услугами, посмотреть работы "
    "и записаться на процедуру.\n\n"
    "Выберите интересующий вас раздел ниже."
)


async def reset(message: Message, state: FSMContext) -> None:
    """Сбрасывает сценарий записи (и убирает кнопку телефона, если она висит)."""
    if await state.get_state() == BookingForm.phone.state:
        await remove_reply_kb(message)
    await state.clear()


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext, settings: Settings) -> None:
    await reset(message, state)
    await message.answer(WELCOME, reply_markup=kb.main_menu(message.from_user.id == settings.admin_id))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, settings: Settings) -> None:
    await reset(message, state)
    await message.answer("Хорошо, отменила 💗\n\nВыберите раздел:",
                         reply_markup=kb.main_menu(message.from_user.id == settings.admin_id))


@router.callback_query(F.data == "menu:main")
async def menu_main(cb: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, WELCOME, kb.main_menu(cb.from_user.id == settings.admin_id))


@router.callback_query(F.data == "menu:services")
async def menu_services(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, "💅 <b>Услуги и цены</b>\n\nВыберите услугу, чтобы узнать подробности:",
               kb.services_list())


@router.callback_query(F.data.startswith("svc:"))
async def service_card(cb: CallbackQuery, state: FSMContext) -> None:
    service = get_service(cb.data.removeprefix("svc:"))
    if service is None:
        await cb.answer("Услуга не найдена", show_alert=True)
        return
    await cb.answer()
    await state.clear()
    text = (
        f"💅 <b>{esc(service.name)}</b>\n\n"
        f"{esc(service.description)}\n\n"
        f"💰 Стоимость: {service.price} ₽\n"
        f"⏱ Длительность: ~{fmt_duration(service.duration_min)}"
    )
    await show(cb, text, kb.service_card(service))


@router.callback_query(F.data == "menu:about")
async def menu_about(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    specialties = "\n".join(f"• {esc(s)}" for s in MASTER.specialties)
    text = (
        f"👩 <b>{esc(MASTER.title)}</b>\n"
        f"Мастер ногтевого сервиса · {esc(MASTER.city)}\n\n"
        f"«{esc(MASTER.about)}»\n\n"
        f"<b>Специализация</b>\n{specialties}"
    )
    await show(cb, text, kb.about())


@router.callback_query(F.data == "menu:reviews")
async def menu_reviews(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    items = "\n\n".join(f"⭐️ <b>{esc(n)}</b>\n{esc(t)}" for n, t in REVIEWS)
    text = (
        f"💬 <b>Отзывы</b>\n\n{items}\n\n"
        "<i>ℹ️ Это примеры для демонстрации интерфейса, "
        "а не реальные отзывы клиентов.</i>"
    )
    await show(cb, text, kb.about())


@router.callback_query(F.data == "menu:contacts")
async def menu_contacts(cb: CallbackQuery, state: FSMContext, db: Database) -> None:
    await cb.answer()
    await state.clear()
    text = (
        "📍 <b>Адрес и контакты</b>\n\n"
        f"Адрес: {esc(MASTER.address)}\n"
        f"График работы:\n{fmt_week_compact(await db.get_week())}\n\n"
        f"Telegram: {esc(MASTER.contact)}\n\n"
        "<i>Адрес демонстрационный.</i>"
    )
    await show(cb, text, kb.contacts())
