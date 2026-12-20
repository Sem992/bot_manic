"""Галерея «Мои работы»."""
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InputMediaPhoto, Message

from bot import keyboards as kb
from bot.catalog import load_works
from bot.utils import esc, safe_delete, show

router = Router(name="works")


@router.callback_query(F.data == "works:noop")
async def noop(cb: CallbackQuery) -> None:
    await cb.answer()


@router.callback_query(F.data == "menu:works")
async def open_gallery(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_work(cb, 0)


@router.callback_query(F.data.regexp(r"^works:\d+$"))
async def switch_work(cb: CallbackQuery) -> None:
    await _show_work(cb, int(cb.data.split(":")[1]))


async def _show_work(cb: CallbackQuery, index: int) -> None:
    await cb.answer()
    works = load_works()
    if not works:
        await show(cb, "🖼 <b>Мои работы</b>\n\nСкоро здесь появятся фотографии 💗", kb.home_only())
        return
    index %= len(works)  # шаг по сохранённой кнопке не ломается, если фото убрали
    work = works[index]
    caption = f"🖼 <b>Работа {index + 1} из {len(works)}</b>\n{esc(work.caption)}"
    markup = kb.gallery(index, len(works))
    msg = cb.message
    if not isinstance(msg, Message):
        return
    # shortcut: фото грузится с диска каждый раз, file_id не кешируем — при росте галереи добавить кеш
    photo = FSInputFile(work.path)
    if msg.photo:
        try:
            await msg.edit_media(InputMediaPhoto(media=photo, caption=caption), reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                raise
    else:
        await safe_delete(msg)
        await msg.answer_photo(photo, caption=caption, reply_markup=markup)
