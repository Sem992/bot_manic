"""Все клавиатуры бота."""
from datetime import date

from aiogram.types import (
    InlineKeyboardButton as Btn,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.catalog import MASTER, SERVICES, Service
from bot.utils import STATUS_ICON, fmt_date_button, fmt_id

BACK_TXT = "⬅️ Назад"
CANCEL_TXT = "✖️ Отмена"

HOME = Btn(text="🏠 В меню", callback_data="menu:main")


def _kb(rows: list[list[Btn]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _grid(buttons: list[Btn], cols: int) -> list[list[Btn]]:
    return [buttons[i:i + cols] for i in range(0, len(buttons), cols)]


# ---------- главное меню и разделы ----------

def main_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [Btn(text="📅 Записаться", callback_data="menu:book")],
        [Btn(text="💅 Услуги и цены", callback_data="menu:services"),
         Btn(text="🖼 Мои работы", callback_data="menu:works")],
        [Btn(text="👩 Обо мне", callback_data="menu:about"),
         Btn(text="💬 Отзывы", callback_data="menu:reviews")],
        [Btn(text="📍 Адрес и контакты", callback_data="menu:contacts")],
    ]
    if is_admin:
        rows.append([Btn(text="🛠 Админ-панель", callback_data="adm:menu")])
    return _kb(rows)


def home_only() -> InlineKeyboardMarkup:
    return _kb([[HOME]])


def about() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="📅 Записаться", callback_data="menu:book")], [HOME]])


def contacts() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="💬 Написать мастеру", url=MASTER.contact_url)], [HOME]])


def services_list() -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"{s.name} · {s.price} ₽", callback_data=f"svc:{s.id}")] for s in SERVICES]
    rows.append([HOME])
    return _kb(rows)


def service_card(service: Service) -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="✨ Записаться на эту услугу", callback_data=f"book:svc:{service.id}")],
        [Btn(text="⬅️ К услугам", callback_data="menu:services"), HOME],
    ])


def gallery(index: int, total: int) -> InlineKeyboardMarkup:
    rows = []
    if total > 1:
        rows.append([
            Btn(text="◀️", callback_data=f"works:{(index - 1) % total}"),
            Btn(text=f"{index + 1} / {total}", callback_data="works:noop"),
            Btn(text="▶️", callback_data=f"works:{(index + 1) % total}"),
        ])
    rows.append([Btn(text="📅 Записаться", callback_data="menu:book")])
    rows.append([HOME])
    return _kb(rows)


# ---------- запись ----------

def _nav(back_to: str | None) -> list[Btn]:
    row = []
    if back_to:
        row.append(Btn(text="⬅️ Назад", callback_data=f"book:back:{back_to}"))
    row.append(Btn(text="✖️ Отмена", callback_data="book:cancel"))
    return row


def book_services() -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"{s.name} · {s.price} ₽", callback_data=f"book:svc:{s.id}")]
            for s in SERVICES]
    rows.append(_nav(None))
    return _kb(rows)


def book_dates(days: list[date]) -> InlineKeyboardMarkup:
    buttons = [Btn(text=fmt_date_button(d), callback_data=f"book:date:{d.isoformat()}")
               for d in days]
    return _kb(_grid(buttons, 3) + [_nav("service")])


def book_times(slots: list[str]) -> InlineKeyboardMarkup:
    buttons = [Btn(text=t, callback_data=f"book:time:{t}") for t in slots]
    return _kb(_grid(buttons, 3) + [_nav("date")])


def book_name(suggested: str | None) -> InlineKeyboardMarkup:
    rows = []
    if suggested:
        rows.append([Btn(text=f"Меня зовут {suggested}", callback_data="book:usename")])
    rows.append(_nav("time"))
    return _kb(rows)


def book_phone() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Отправить мой номер", request_contact=True)],
            [KeyboardButton(text=BACK_TXT), KeyboardButton(text=CANCEL_TXT)],
        ],
        resize_keyboard=True,
        input_field_placeholder="или введите: +7 900 123-45-67",
    )


def book_confirm() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="✅ Отправить заявку", callback_data="book:confirm")],
        _nav("phone"),
    ])


def after_booking() -> InlineKeyboardMarkup:
    return _kb([[HOME]])


def rebook() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="📅 Выбрать другое время", callback_data="menu:book")], [HOME]])


# ---------- админ ----------

def admin_menu() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="🆕 Новые заявки", callback_data="adm:list:new:0")],
        [Btn(text="📋 Все заявки", callback_data="adm:list:all:0")],
        [Btn(text="🗂 По статусам", callback_data="adm:statuses")],
        [Btn(text="📊 Статистика", callback_data="adm:stats")],
        [HOME],
    ])


def admin_statuses() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="🆕 Ожидают подтверждения", callback_data="adm:list:new:0")],
        [Btn(text="✅ Подтверждённые", callback_data="adm:list:confirmed:0")],
        [Btn(text="❌ Отклонённые", callback_data="adm:list:rejected:0")],
        [Btn(text="⬅️ Админ-панель", callback_data="adm:menu")],
    ])


def admin_back() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="⬅️ Админ-панель", callback_data="adm:menu")]])


def admin_list(requests: list[dict], flt: str, page: int, total: int,
               page_size: int) -> InlineKeyboardMarkup:
    rows = []
    for r in requests:
        label = (f"{STATUS_ICON[r['status']]} {fmt_id(r['id'])} · {r['client_name']} · "
                 f"{r['date'][8:]}.{r['date'][5:7]} {r['time']}")
        rows.append([Btn(text=label, callback_data=f"adm:view:{r['id']}:{flt}:{page}")])
    pages = max(1, -(-total // page_size))
    if pages > 1:
        rows.append([
            Btn(text="◀️", callback_data=f"adm:list:{flt}:{(page - 1) % pages}"),
            Btn(text=f"{page + 1} / {pages}", callback_data="adm:noop"),
            Btn(text="▶️", callback_data=f"adm:list:{flt}:{(page + 1) % pages}"),
        ])
    rows.append([Btn(text="⬅️ Админ-панель", callback_data="adm:menu")])
    return _kb(rows)


def request_actions(request_id: int, is_new: bool, back: str = "adm:list:new:0") -> InlineKeyboardMarkup:
    rows = []
    if is_new:
        rows.append([Btn(text="✅ Подтвердить", callback_data=f"req:ok:{request_id}"),
                     Btn(text="❌ Отклонить", callback_data=f"req:no:{request_id}")])
    rows.append([Btn(text="⬅️ К заявкам", callback_data=back),
                 Btn(text="🛠 Админ-панель", callback_data="adm:menu")])
    return _kb(rows)
