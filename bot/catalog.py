"""Данные демонстрационного мастера: профиль, услуги, отзывы, галерея.

Сейчас мастер один. Для нескольких мастеров этот модуль превращается
в загрузку профиля по master_id (см. README, раздел «Новый мастер»).
"""
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from bot.config import BASE_DIR

log = logging.getLogger(__name__)

MASTER_ID = "alina"

# Стартовый график только для новой пустой базы (ежедневно 10:00–20:00).
# Дальше мастер меняет его в админ-панели: «Расписание».
DEFAULT_WORK_START = "10:00"
DEFAULT_WORK_END = "20:00"
WORKS_DIR = BASE_DIR / "assets" / "works"


@dataclass(frozen=True)
class Master:
    id: str
    name: str
    title: str
    city: str
    address: str
    contact: str  # @username
    about: str
    specialties: tuple[str, ...]

    @property
    def contact_url(self) -> str:
        return f"https://t.me/{self.contact.lstrip('@')}"


MASTER = Master(
    id=MASTER_ID,
    name="Алина",
    title="Алина | Nail Studio",
    city="Тюмень",
    address="Тюмень, ул. Республики, 65",
    contact="@beautyflow_demo",
    about=(
        "Привет! Меня зовут Алина. Я мастер ногтевого сервиса. "
        "Помогаю создавать красивые и аккуратные ногти, уделяя внимание "
        "каждой детали. Буду рада видеть вас у себя!"
    ),
    specialties=("Маникюр", "Покрытие гель-лаком", "Укрепление ногтей", "Наращивание"),
)


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    price: int
    duration_min: int  # демонстрационные значения
    description: str


SERVICES: tuple[Service, ...] = (
    Service("manicure", "Маникюр без покрытия", 1000, 60,
            "Аккуратный классический маникюр: форма, уход за кутикулой и финишный уход."),
    Service("manicure_gel", "Маникюр + гель-лак", 1800, 120,
            "Маникюр и стойкое покрытие гель-лаком в выбранном цвете."),
    Service("strengthening", "Укрепление ногтей", 2000, 120,
            "Укрепление натуральных ногтей для прочности и ровной поверхности."),
    Service("extension", "Наращивание", 2500, 180,
            "Наращивание с подбором комфортной длины и формы."),
    Service("removal", "Снятие покрытия", 300, 30,
            "Бережное снятие покрытия без вреда для ногтевой пластины."),
)


def get_service(service_id: str | None) -> Service | None:
    return next((s for s in SERVICES if s.id == service_id), None)


# Демонстрационные отзывы: показываются с пометкой, что они не настоящие.
REVIEWS: tuple[tuple[str, str], ...] = (
    ("Анна", "Очень аккуратный маникюр, покрытие держится уже третью неделю. Уютно и спокойно 💗"),
    ("Мария", "Приятная атмосфера и внимание к деталям. Обязательно приду ещё!"),
    ("Ольга", "Всё быстро, чисто и красиво. Спасибо за отличное настроение ✨"),
)


@dataclass(frozen=True)
class Work:
    path: Path
    caption: str


def load_works() -> list[Work]:
    """Читает assets/works/works.json: [{"file": "a.png", "caption": "..."}].

    Записи с отсутствующими файлами пропускаются — бот не падает.
    """
    index = WORKS_DIR / "works.json"
    try:
        items = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("Не удалось прочитать %s — галерея будет пустой", index)
        return []
    works = []
    for item in items:
        try:
            path = WORKS_DIR / Path(item["file"]).name  # только имя файла: без выхода из папки
            caption = str(item.get("caption", ""))
        except (KeyError, TypeError, AttributeError):
            continue
        if path.is_file():
            works.append(Work(path, caption))
        else:
            log.warning("Файл галереи не найден: %s", path)
    return works
