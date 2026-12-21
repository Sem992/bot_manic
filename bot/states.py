from aiogram.fsm.state import State, StatesGroup


class BookingForm(StatesGroup):
    service = State()
    date = State()
    time = State()
    name = State()
    phone = State()
    confirm = State()


class ManualForm(StatesGroup):
    """Запись, которую мастер добавляет сам (клиент пришёл мимо бота)."""
    service = State()
    date = State()
    time = State()
    name = State()
    phone = State()
    confirm = State()


class ScheduleForm(StatesGroup):
    """Ожидание текстового ввода мастером в разделе «Расписание»."""
    week_hours = State()   # часы дня недели, в данных: wd
    week_break = State()   # перерыв дня недели, в данных: wd
    exc_date = State()     # дата исключения
    exc_hours = State()    # часы на дату, в данных: date
    exc_break = State()    # перерыв на дату, в данных: date
