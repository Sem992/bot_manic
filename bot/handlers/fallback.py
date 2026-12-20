"""Последний роутер: устаревшие кнопки, лишние сообщения и необработанные ошибки."""
import contextlib
import logging

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ErrorEvent, Message

from bot import keyboards as kb
from bot.config import Settings
from bot.handlers.common import WELCOME
from bot.utils import show

log = logging.getLogger(__name__)
router = Router(name="fallback")


@router.callback_query()
async def stale_button(cb: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    # Сюда попадают кнопки старых сообщений (например, после перезапуска бота).
    await cb.answer("Эта кнопка устарела — открываю меню")
    await state.clear()
    await show(cb, WELCOME, kb.main_menu(cb.from_user.id == settings.admin_id))


@router.message()
async def any_message(message: Message, state: FSMContext, settings: Settings) -> None:
    if await state.get_state():
        await message.answer("Пожалуйста, пользуйтесь кнопками под сообщением 💗\n"
                             "Чтобы выйти, отправьте /cancel")
        return
    await message.answer(WELCOME, reply_markup=kb.main_menu(message.from_user.id == settings.admin_id))


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    log.error("Ошибка при обработке обновления", exc_info=event.exception)
    cb = event.update.callback_query
    if cb is not None:
        with contextlib.suppress(Exception):
            await cb.answer("Что-то пошло не так. Попробуйте ещё раз 💗", show_alert=True)
    return True
