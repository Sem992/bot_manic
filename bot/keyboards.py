"""Все клавиатуры бота."""
from datetime import date

from aiogram.types import (
    InlineKeyboardButton as Btn,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.catalog import MASTER, SERVICES, Service
from bot.schedule import WD_SHORT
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

def _nav(back_to: str | None, prefix: str = "book") -> list[Btn]:
    row = []
    if back_to:
        row.append(Btn(text="⬅️ Назад", callback_data=f"{prefix}:back:{back_to}"))
    row.append(Btn(text="✖️ Отмена", callback_data=f"{prefix}:cancel"))
    return row


def book_services(prefix: str = "book") -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"{s.name} · {s.price} ₽", callback_data=f"{prefix}:svc:{s.id}")]
            for s in SERVICES]
    rows.append(_nav(None, prefix))
    return _kb(rows)


def book_dates(days: list[date], prefix: str = "book") -> InlineKeyboardMarkup:
    buttons = [Btn(text=fmt_date_button(d), callback_data=f"{prefix}:date:{d.isoformat()}")
               for d in days]
    return _kb(_grid(buttons, 3) + [_nav("service", prefix)])


def book_times(slots: list[str], prefix: str = "book") -> InlineKeyboardMarkup:
    buttons = [Btn(text=t, callback_data=f"{prefix}:time:{t}") for t in slots]
    return _kb(_grid(buttons, 3) + [_nav("date", prefix)])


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
        [Btn(text="📥 Заявки", callback_data="adm:requests")],
        [Btn(text="🗓 Расписание", callback_data="sch:menu")],
        [Btn(text="📆 Занятость", callback_data="occ:menu")],
        [Btn(text="➕ Добавить запись", callback_data="man:start")],
        [HOME],
    ])


def admin_requests() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="🆕 Новые заявки", callback_data="adm:list:new:0")],
        [Btn(text="📋 Все заявки", callback_data="adm:list:all:0")],
        [Btn(text="🗂 По статусам", callback_data="adm:statuses")],
        [Btn(text="📊 Статистика", callback_data="adm:stats")],
        [Btn(text="⬅️ Админ-панель", callback_data="adm:menu")],
    ])


def admin_statuses() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="🆕 Ожидают подтверждения", callback_data="adm:list:new:0")],
        [Btn(text="✅ Подтверждённые", callback_data="adm:list:confirmed:0")],
        [Btn(text="❌ Отклонённые", callback_data="adm:list:rejected:0")],
        [Btn(text="🚫 Отменённые", callback_data="adm:list:cancelled:0")],
        [Btn(text="⬅️ Заявки", callback_data="adm:requests")],
    ])


def admin_back() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="⬅️ Заявки", callback_data="adm:requests")]])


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
    rows.append([Btn(text="⬅️ Заявки", callback_data="adm:requests")])
    return _kb(rows)


def request_actions(request_id: int, status: str, back: str = "adm:list:new:0") -> InlineKeyboardMarkup:
    rows = []
    if status == "new":
        rows.append([Btn(text="✅ Подтвердить", callback_data=f"req:ok:{request_id}"),
                     Btn(text="❌ Отклонить", callback_data=f"req:no:{request_id}")])
    elif status == "confirmed":
        rows.append([Btn(text="🚫 Отменить запись", callback_data=f"req:cx:{request_id}")])
    rows.append([Btn(text="⬅️ Назад", callback_data=back),
                 Btn(text="🛠 Админ-панель", callback_data="adm:menu")])
    return _kb(rows)


def cancel_confirm(request_id: int) -> InlineKeyboardMarkup:
    return _kb([[Btn(text="🚫 Да, отменить", callback_data=f"req:cxy:{request_id}"),
                 Btn(text="Нет", callback_data=f"adm:view:{request_id}:all:0")]])


# ---------- админ: расписание ----------

def _hours_label(day: dict) -> str:
    return f"{day['start']}–{day['end']}" if day["is_working"] else "выходной"


def sch_menu() -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="📆 Еженедельный график", callback_data="sch:week")],
        [Btn(text="🗓 Исключения по датам", callback_data="sch:exc")],
        [Btn(text="⬅️ Админ-панель", callback_data="adm:menu")],
    ])


def sch_week(week: list[dict]) -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"{WD_SHORT[d['weekday']]} · {_hours_label(d)}",
                 callback_data=f"sch:day:{d['weekday']}")] for d in week]
    rows.append([Btn(text="⬅️ Расписание", callback_data="sch:menu")])
    return _kb(rows)


def sch_day(weekday: int, day: dict) -> InlineKeyboardMarkup:
    rows = [[Btn(text="🚫 Сделать выходным" if day["is_working"] else "✅ Сделать рабочим",
                 callback_data=f"sch:tgl:{weekday}")],
            [Btn(text="🕐 Изменить часы", callback_data=f"sch:hrs:{weekday}")]]
    if day["is_working"]:
        rows.append([Btn(text="☕ Добавить перерыв", callback_data=f"sch:brk:{weekday}")])
    rows += [[Btn(text=f"🗑 Перерыв {b['start']}–{b['end']}", callback_data=f"sch:dbrk:{b['id']}")]
             for b in day["breaks"]]
    rows.append([Btn(text="⬅️ К графику", callback_data="sch:week")])
    return _kb(rows)


def sch_exceptions(items: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for e in items:
        d = date.fromisoformat(e["date"])
        state = f"{e['start']}–{e['end']}" if e["is_working"] else "закрыто"
        rows.append([Btn(text=f"{fmt_date_button(d)} · {state}", callback_data=f"sch:exd:{e['date']}")])
    rows.append([Btn(text="➕ Добавить дату", callback_data="sch:exnew")])
    rows.append([Btn(text="⬅️ Расписание", callback_data="sch:menu")])
    return _kb(rows)


def sch_exc_pick(days: list[date]) -> InlineKeyboardMarkup:
    buttons = [Btn(text=fmt_date_button(d), callback_data=f"sch:exd:{d.isoformat()}") for d in days]
    return _kb(_grid(buttons, 3) + [[Btn(text="✖️ Отмена", callback_data="sch:exc")]])


def sch_exc_day(iso: str, exc: dict | None, working: bool) -> InlineKeyboardMarkup:
    rows = [[Btn(text="🚫 Закрыть дату", callback_data=f"sch:excl:{iso}")],
            [Btn(text="🕐 Открыть / изменить часы", callback_data=f"sch:exh:{iso}")]]
    if working:
        rows.append([Btn(text="☕ Добавить перерыв", callback_data=f"sch:exb:{iso}")])
    if exc:
        rows += [[Btn(text=f"🗑 Перерыв {b['start']}–{b['end']}", callback_data=f"sch:dbrk:{b['id']}")]
                 for b in exc["breaks"]]
        rows.append([Btn(text="↩️ Вернуть обычный график", callback_data=f"sch:exdel:{iso}")])
    rows.append([Btn(text="⬅️ К исключениям", callback_data="sch:exc")])
    return _kb(rows)


def cancel_input(back_cb: str) -> InlineKeyboardMarkup:
    return _kb([[Btn(text="✖️ Отмена", callback_data=back_cb)]])


# ---------- админ: занятость ----------

def occ_dates(days: list[tuple[date, int]]) -> InlineKeyboardMarkup:
    buttons = [Btn(text=fmt_date_button(d) + (f" · {n}" if n else ""),
                   callback_data=f"occ:day:{d.isoformat()}") for d, n in days]
    return _kb(_grid(buttons, 3) + [[Btn(text="⬅️ Админ-панель", callback_data="adm:menu")]])


def occ_day(bookings: list[dict], iso: str) -> InlineKeyboardMarkup:
    rows = [[Btn(text=f"{STATUS_ICON[r['status']]} {r['time']} · {r['client_name']}",
                 callback_data=f"occ:view:{r['id']}:{iso}")] for r in bookings]
    rows.append([Btn(text="➕ Добавить запись", callback_data="man:start")])
    rows.append([Btn(text="⬅️ К датам", callback_data="occ:menu"),
                 Btn(text="🛠 Админ-панель", callback_data="adm:menu")])
    return _kb(rows)


# ---------- админ: ручная запись ----------

def manual_nav(back_to: str) -> InlineKeyboardMarkup:
    return _kb([_nav(back_to, "man")])


def manual_confirm() -> InlineKeyboardMarkup:
    return _kb([[Btn(text="✅ Создать запись", callback_data="man:confirm")], _nav("phone", "man")])


def manual_done(iso: str) -> InlineKeyboardMarkup:
    return _kb([
        [Btn(text="➕ Добавить ещё", callback_data="man:start")],
        [Btn(text="📆 Занятость на эту дату", callback_data=f"occ:day:{iso}")],
        [Btn(text="🛠 Админ-панель", callback_data="adm:menu")],
    ])
