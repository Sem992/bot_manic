"""Админ-панель и обработка заявок. Доступна только пользователю с ADMIN_ID."""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot import keyboards as kb
from bot.catalog import MASTER
from bot.config import Settings
from bot.db import Database
from bot.utils import esc, fmt_date, fmt_id, request_text, show

log = logging.getLogger(__name__)
PAGE_SIZE = 5

LIST_TITLES = {
    "new": "🆕 Ожидают подтверждения",
    "confirmed": "✅ Подтверждённые",
    "rejected": "❌ Отклонённые",
    "all": "📋 Все заявки",
}


class IsAdmin(BaseFilter):
    async def __call__(self, event: TelegramObject, settings: Settings) -> bool:
        user = getattr(event, "from_user", None)
        return user is not None and user.id == settings.admin_id


router = Router(name="admin")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


async def _admin_menu_text(db: Database) -> str:
    s = await db.stats()
    return f"🛠 <b>Админ-панель</b>\n\nНовых заявок: {s['new']}\nВсего заявок: {s['total']}"


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    await message.answer(await _admin_menu_text(db), reply_markup=kb.admin_menu())


@router.callback_query(F.data == "adm:menu")
async def admin_menu(cb: CallbackQuery, state: FSMContext, db: Database) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, await _admin_menu_text(db), kb.admin_menu())


@router.callback_query(F.data == "adm:noop")
async def noop(cb: CallbackQuery) -> None:
    await cb.answer()


@router.callback_query(F.data == "adm:statuses")
async def admin_statuses(cb: CallbackQuery) -> None:
    await cb.answer()
    await show(cb, "🗂 <b>Заявки по статусам</b>", kb.admin_statuses())


@router.callback_query(F.data == "adm:stats")
async def admin_stats(cb: CallbackQuery, db: Database) -> None:
    await cb.answer()
    s = await db.stats()
    text = (
        "📊 <b>Статистика</b>\n\n"
        f"Всего заявок: {s['total']}\n"
        f"Новых: {s['new']}\n"
        f"Подтверждено: {s['confirmed']}\n"
        f"Отклонено: {s['rejected']}"
    )
    await show(cb, text, kb.admin_back())


@router.callback_query(F.data.regexp(r"^adm:list:(new|confirmed|rejected|all):\d{1,4}$"))
async def admin_list(cb: CallbackQuery, db: Database) -> None:
    await cb.answer()
    _, _, flt, page_raw = cb.data.split(":")
    status = None if flt == "all" else flt
    total = (await db.stats())["total" if status is None else status]
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(int(page_raw), pages - 1)
    items = await db.list_requests(status, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    text = f"<b>{LIST_TITLES[flt]}</b> · {total}"
    if not items:
        text += "\n\nЗдесь пока пусто 💗"
    await show(cb, text, kb.admin_list(items, flt, page, total, PAGE_SIZE))


@router.callback_query(F.data.regexp(r"^adm:view:\d+:(new|confirmed|rejected|all):\d{1,4}$"))
async def admin_view(cb: CallbackQuery, db: Database, settings: Settings) -> None:
    _, _, rid, flt, page = cb.data.split(":")
    request = await db.get_request(int(rid))
    if request is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return
    await cb.answer()
    await show(
        cb,
        request_text(request, f"📄 <b>Заявка {fmt_id(request['id'])}</b>", settings.tz),
        kb.request_actions(request["id"], request["status"] == "new", back=f"adm:list:{flt}:{page}"),
    )


@router.callback_query(F.data.regexp(r"^req:(ok|no):\d+$"))
async def decide(cb: CallbackQuery, db: Database, settings: Settings, bot: Bot) -> None:
    _, action, rid_raw = cb.data.split(":")
    rid = int(rid_raw)
    new_status = "confirmed" if action == "ok" else "rejected"

    changed = await db.set_status_if_new(rid, new_status)
    request = await db.get_request(rid)
    if request is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return

    title = f"📄 <b>Заявка {fmt_id(rid)}</b>"
    markup = kb.request_actions(rid, is_new=False)
    if not changed:
        # Уже обработана (повторное нажатие или другое сообщение с кнопками).
        await cb.answer("Эта заявка уже обработана", show_alert=True)
        await show(cb, request_text(request, title, settings.tz), markup)
        return

    await cb.answer("Готово")
    await show(cb, request_text(request, title, settings.tz), markup)
    await _notify_client(bot, request)


async def _notify_client(bot: Bot, r: dict) -> None:
    when = f"{fmt_date(r['date'])}, {r['time']}"
    if r["status"] == "confirmed":
        text = (
            f"✅ <b>Заявка {fmt_id(r['id'])} подтверждена!</b>\n\n"
            f"{esc(r['service_name'])}\n{when}\n\n"
            f"Ждём вас: {esc(MASTER.address)} 💗"
        )
        markup = kb.after_booking()
    else:
        text = (
            f"К сожалению, мастер не может принять вас {when} "
            f"(заявка {fmt_id(r['id'])}).\n\n"
            "Пожалуйста, выберите другое время — буду рада вас видеть 💗"
        )
        markup = kb.rebook()
    try:
        await bot.send_message(r["client_tg_id"], text, reply_markup=markup)
    except Exception:
        # Клиент мог заблокировать бота — статус всё равно сохранён.
        log.warning("Не удалось уведомить клиента по заявке %s", r["id"], exc_info=True)

