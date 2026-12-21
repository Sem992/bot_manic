"""Правила рабочего дня и расчёт свободного времени.

Чистые функции: без базы и Telegram. Их используют и показ кнопок клиенту,
и атомарная проверка внутри транзакции (db.create_request) — логика одна.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable

# Начало процедур — по сетке от начала рабочего дня (10:00, 11:00, ...).
# shortcut: шаг фиксирован (60 мин); понадобится другой — менять здесь.
SLOT_STEP_MIN = 60
DAYS_AHEAD = 14       # на сколько дней вперёд клиент видит запись
MAX_EXCEPTION_DAYS = 366

WD_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

Interval = tuple[int, int]  # минуты от полуночи: [начало, конец)


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def fmt_min(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


@dataclass(frozen=True)
class DayHours:
    start: int
    end: int
    breaks: tuple[Interval, ...] = ()


@dataclass
class Rules:
    """Что действует в конкретную дату: исключение важнее еженедельного графика."""
    weekly: dict[int, DayHours | None]       # день недели (0=пн) -> часы; None = выходной
    exceptions: dict[str, DayHours | None]   # YYYY-MM-DD -> часы; None = дата закрыта

    def hours(self, day: date) -> DayHours | None:
        iso = day.isoformat()
        if iso in self.exceptions:
            return self.exceptions[iso]
        return self.weekly.get(day.weekday())


def free_starts(hours: DayHours | None, duration_min: int, busy: Iterable[Interval],
                day: date, now: datetime) -> list[str]:
    """Время начала («ЧЧ:ММ»), на которое можно записаться.

    Процедура целиком должна уместиться в рабочие часы и не пересекаться
    с перерывами и активными записями. Конец одной записи = начало другой — можно.
    """
    if hours is None or day < now.date():
        return []
    earliest = now.hour * 60 + now.minute + 1 if day == now.date() else 0
    blocked = (*hours.breaks, *busy)
    result = []
    start = hours.start
    while start + duration_min <= hours.end:
        end = start + duration_min
        if start >= earliest and not any(start < b_end and end > b_start for b_start, b_end in blocked):
            result.append(fmt_min(start))
        start += SLOT_STEP_MIN
    return result


# ---------- разбор ввода мастера ----------

_RANGE_RE = re.compile(r"\s*(\d{1,2})(?::(\d{2}))?\s*[-–—]\s*(\d{1,2})(?::(\d{2}))?\s*")
_DATE_RE = re.compile(r"\s*(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?\s*")


def parse_range(text: str | None) -> tuple[str, str] | None:
    """«10-19», «10:00–19:30» -> ('10:00', '19:30'); None, если не время или конец не позже начала."""
    m = _RANGE_RE.fullmatch(text or "")
    if not m:
        return None
    h1, m1, h2, m2 = int(m[1]), int(m[2] or 0), int(m[3]), int(m[4] or 0)
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        return None
    start, end = h1 * 60 + m1, h2 * 60 + m2
    return (fmt_min(start), fmt_min(end)) if start < end else None


def parse_date(text: str | None, today: date) -> date | None:
    """«25.12», «25.12.2026», «25/12/26». Без года — ближайшая такая дата, не раньше сегодня."""
    m = _DATE_RE.fullmatch(text or "")
    if not m:
        return None
    day, month = int(m[1]), int(m[2])
    try:
        if m[3]:
            year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            result = date(year, month, day)
        else:
            result = date(today.year, month, day)
            if result < today:
                result = date(today.year + 1, month, day)
    except ValueError:
        return None
    return result if today <= result <= today + timedelta(days=MAX_EXCEPTION_DAYS) else None


# ---------- текст ----------

def fmt_week_compact(week: list[dict]) -> str:
    """Для клиента: подряд идущие дни с одинаковыми часами склеиваются («Вт–Пт: 10:00–19:00»)."""
    runs: list[list] = []
    for d in sorted(week, key=lambda x: x["weekday"]):
        label = f"{d['start']}–{d['end']}" if d["is_working"] else "выходной"
        if runs and runs[-1][2] == label:
            runs[-1][1] = d["weekday"]
        else:
            runs.append([d["weekday"], d["weekday"], label])
    lines = []
    for first, last, label in runs:
        days = WD_SHORT[first] if first == last else f"{WD_SHORT[first]}–{WD_SHORT[last]}"
        lines.append(f"{days}: {label}")
    return "\n".join(lines)
