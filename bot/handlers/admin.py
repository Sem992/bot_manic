"""Админ-панель: главное меню, заявки, подтверждение/отклонение/отмена.
Доступна только пользователю с ADMIN_ID. Расписание, занятость и ручная запись — в соседних модулях."""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import keyboards as kb
from bot.catalog import MASTER
from bot.config import Settings
from bot.db import ACTIVE, Database
from bot.filters import IsAdmin
from bot.utils import esc, fmt_date, fmt_id, request_text, show

log = logging.getLogger(__name__)
PAGE_SIZE = 5

LIST_TITLES = {
    "new": "🆕 Ожидают подтверждения",
    "confirmed": "✅ Подтверждённые",
    "rejected": "❌ Отклонённые",
    "cancelled": "🚫 Отменённые",
    "all": "📋 Все заявки",
}

router = Router(name="admin")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


async def _admin_menu_text(db: Database) -> str:
    s = await db.stats()
    return f"🛠 <b>Администрирование</b>\n\nНовых заявок: {s['new']}\nВсего заявок: {s['total']}"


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


@router.callback_query(F.data == "adm:requests")
async def admin_requests(cb: CallbackQuery, db: Database) -> None:
    await cb.answer()
    s = await db.stats()
    await show(cb, f"📥 <b>Заявки</b>\n\nНовых: {s['new']} · всего: {s['total']}", kb.admin_requests())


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
        f"Отклонено: {s['rejected']}\n"
        f"Отменено: {s['cancelled']}"
    )
    await show(cb, text, kb.admin_back())


@router.callback_query(F.data.regexp(r"^adm:list:(new|confirmed|rejected|cancelled|all):\d{1,4}$"))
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


async def _show_card(cb: CallbackQuery, db: Database, settings: Settings, rid: int, back: str) -> None:
    request = await db.get_request(rid)
    if request is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return
    await cb.answer()
    await show(
        cb,
        request_text(request, f"📄 <b>Заявка {fmt_id(rid)}</b>", settings.tz),
        kb.request_actions(rid, request["status"], back=back),
    )


@router.callback_query(F.data.regexp(r"^adm:view:\d+:(new|confirmed|rejected|cancelled|all):\d{1,4}$"))
async def admin_view(cb: CallbackQuery, db: Database, settings: Settings) -> None:
    _, _, rid, flt, page = cb.data.split(":")
    await _show_card(cb, db, settings, int(rid), f"adm:list:{flt}:{page}")


@router.callback_query(F.data.regexp(r"^occ:view:\d+:\d{4}-\d{2}-\d{2}$"))
async def occupancy_view(cb: CallbackQuery, db: Database, settings: Settings) -> None:
    _, _, rid, iso = cb.data.split(":")
    await _show_card(cb, db, settings, int(rid), f"occ:day:{iso}")


@router.callback_query(F.data.regexp(r"^req:(ok|no):\d+$"))
async def decide(cb: CallbackQuery, db: Database, settings: Settings, bot: Bot) -> None:
    _, action, rid_raw = cb.data.split(":")
    rid = int(rid_raw)
    new_status = "confirmed" if action == "ok" else "rejected"

    # Подтверждение оставляет время занятым, отклонение освобождает его.
    changed = await db.set_status_if_new(rid, new_status)
    request = await db.get_request(rid)
    if request is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return

    title = f"📄 <b>Заявка {fmt_id(rid)}</b>"
    markup = kb.request_actions(rid, request["status"])
    if not changed:
        # Уже обработана (повторное нажатие или другое сообщение с кнопками).
        await cb.answer("Эта заявка уже обработана", show_alert=True)
        await show(cb, request_text(request, title, settings.tz), markup)
        return

    await cb.answer("Готово")
    await show(cb, request_text(request, title, settings.tz), markup)
    await _notify_client(bot, request)


@router.callback_query(F.data.regexp(r"^req:cx:\d+$"))
async def cancel_ask(cb: CallbackQuery, db: Database) -> None:
    rid = int(cb.data.split(":")[2])
    request = await db.get_request(rid)
    if request is None or request["status"] not in ACTIVE:
        await cb.answer("Эту запись уже нельзя отменить", show_alert=True)
        return
    await cb.answer()
    await show(cb, f"Отменить запись {fmt_id(rid)} ({fmt_date(request['date'])}, {request['time']})?\n\n"
                   "Время освободится для других клиентов.", kb.cancel_confirm(rid))


@router.callback_query(F.data.regexp(r"^req:cxy:\d+$"))
async def cancel_do(cb: CallbackQuery, db: Database, settings: Settings, bot: Bot) -> None:
    rid = int(cb.data.split(":")[2])
    changed = await db.cancel_request(rid)
    request = await db.get_request(rid)
    if request is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return
    await cb.answer("Запись отменена" if changed else "Эта запись уже обработана", show_alert=not changed)
    await show(cb, request_text(request, f"📄 <b>Заявка {fmt_id(rid)}</b>", settings.tz),
               kb.request_actions(rid, request["status"]))
    if changed:
        await _notify_client(bot, request)


async def _notify_client(bot: Bot, r: dict) -> None:
    if not r["client_tg_id"]:  # запись добавлена вручную — написать клиенту в Telegram нельзя
        return
    when = f"{fmt_date(r['date'])}, {r['time']}"
    if r["status"] == "confirmed":
        text = (
            f"✅ <b>Заявка {fmt_id(r['id'])} подтверждена!</b>\n\n"
            f"{esc(r['service_name'])}\n{when}\n\n"
            f"Ждём вас: {esc(MASTER.address)} 💗"
        )
        markup = kb.after_booking()
    elif r["status"] == "cancelled":
        text = (
            f"Запись {fmt_id(r['id'])} на {when} отменена мастером.\n\n"
            "Если хотите, выберите другое время 💗"
        )
        markup = kb.rebook()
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
