"""Форматирование, проверка пользовательского ввода и помощники интерфейса."""
import contextlib
import html
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardRemove

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")
MONTHS_SHORT = ("янв", "фев", "мар", "апр", "мая", "июн",
                "июл", "авг", "сен", "окт", "ноя", "дек")
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
WEEKDAYS_FULL = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")

TAKEN_TEXT = "К сожалению, это время уже заняли. Пожалуйста, выберите другое."

STATUS_LABEL = {
    "new": "Ожидает подтверждения",
    "confirmed": "Подтверждена ✅",
    "rejected": "Отклонена ❌",
    "cancelled": "Отменена 🚫",
}
STATUS_ICON = {"new": "🆕", "confirmed": "✅", "rejected": "❌", "cancelled": "🚫"}

esc = html.escape


# ---------- форматирование ----------

def fmt_id(request_id: int) -> str:
    return f"#{request_id:04d}"


def fmt_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1]}"


def fmt_date_button(d: date) -> str:
    return f"{d.day} {MONTHS_SHORT[d.month - 1]}, {WEEKDAYS[d.weekday()]}"


def fmt_duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return " ".join(p for p in (f"{h} ч" if h else "", f"{m} мин" if m else "") if p)


def fmt_created(iso: str, tz: ZoneInfo) -> str:
    return datetime.fromisoformat(iso).astimezone(tz).strftime("%d.%m %H:%M")


def request_text(r: dict, title: str, tz: ZoneInfo | None = None) -> str:
    if r["client_tg_id"]:
        client = f"<a href=\"tg://user?id={r['client_tg_id']}\">{esc(r['client_name'])}</a>"
    else:  # запись добавлена мастером вручную — Telegram ID неизвестен
        client = esc(r["client_name"])
    lines = [
        title, "",
        f"Номер: {fmt_id(r['id'])}",
        f"Клиент: {client}",
        f"Услуга: {esc(r['service_name'])}",
        f"Дата: {fmt_date(r['date'])}",
        f"Время: {r['time']}–{r['end_time']}",
        f"Телефон: {esc(r['phone'])}",
    ]
    if r.get("client_username"):
        lines.append(f"Telegram: @{esc(r['client_username'])}")
    if r.get("source") == "manual":
        lines.append("Источник: добавлена мастером")
    if tz is not None:
        lines.append(f"Создана: {fmt_created(r['created_at'], tz)}")
    lines += ["", f"Статус: {STATUS_LABEL[r['status']]}"]
    return "\n".join(lines)


# ---------- проверка ввода ----------

_NAME_RE = re.compile(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё \-']{1,49}")


def clean_name(raw: str | None) -> str | None:
    name = re.sub(r"\s+", " ", (raw or "").strip())
    return name if _NAME_RE.fullmatch(name) else None


def normalize_phone(raw: str | None) -> str | None:
    s = (raw or "").strip()
    if not re.fullmatch(r"\+?[\d\s\-()]{10,20}", s):
        return None
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    if s.startswith("+") and 11 <= len(digits) <= 15:
        return "+" + digits
    return None


# ---------- помощники Telegram ----------

async def safe_delete(message: Message) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await message.delete()


async def show(cb: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    """Показывает экран на месте нажатой кнопки: правит сообщение или (если это фото) заменяет."""
    msg = cb.message
    if not isinstance(msg, Message):
        await cb.bot.send_message(cb.from_user.id, text, reply_markup=kb)
    elif msg.text:
        try:
            await msg.edit_text(text, reply_markup=kb)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                raise
    else:
        await safe_delete(msg)
        await msg.answer(text, reply_markup=kb)


async def reply(event: CallbackQuery | Message, text: str,
                kb: InlineKeyboardMarkup | None = None) -> None:
    if isinstance(event, CallbackQuery):
        await show(event, text, kb)
    else:
        await event.answer(text, reply_markup=kb)


async def remove_reply_kb(message: Message) -> None:
    """Убирает reply-клавиатуру (кнопка телефона) без лишнего следа в чате."""
    tmp = await message.answer("↩️", reply_markup=ReplyKeyboardRemove())
    await safe_delete(tmp)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
