"""Генерирует демо-картинки для галереи (assets/works). Нужен Pillow (requirements-dev.txt).

Запуск из корня проекта:  python tools/make_placeholders.py
Настоящие фото просто кладите в assets/works и добавляйте в works.json (см. README).
"""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "works"
SIZE = 1080
FONTS = ["C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]

# (фон сверху, фон снизу, акцент, подпись)
PALETTES = [
    ((250, 240, 232), (244, 214, 218), (226, 160, 170), "Нежный френч"),
    ((248, 236, 228), (236, 214, 200), (205, 165, 140), "Бежевый градиент"),
    ((252, 244, 240), (246, 205, 212), (232, 140, 160), "Пудровый гель-лак"),
    ((246, 238, 232), (232, 218, 210), (200, 170, 160), "Молочный минимализм"),
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def gradient(top, bottom) -> Image.Image:
    img = Image.new("RGB", (SIZE, SIZE))
    d = ImageDraw.Draw(img)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        d.line([(0, y), (SIZE, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return img


def centered(d, text, y, f, fill):
    w = d.textlength(text, font=f)
    d.text(((SIZE - w) / 2, y), text, font=f, fill=fill)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    items = []
    for i, (top, bottom, accent, title) in enumerate(PALETTES, 1):
        img = gradient(top, bottom)
        d = ImageDraw.Draw(img)
        # пять «ноготков» — мягкие закруглённые формы
        for k in range(5):
            x = 150 + k * 165
            h = 230 + (k % 3) * 25
            d.rounded_rectangle([x, 380, x + 120, 380 + h], radius=60, fill=accent)
            d.ellipse([x + 22, 400, x + 62, 440], fill=tuple(min(255, c + 40) for c in accent))
        centered(d, title, 110, font(64), (120, 90, 90))
        centered(d, "Nail Studio · демо", 760, font(40), (150, 120, 120))
        centered(d, "демонстрационное изображение", 960, font(30), (170, 145, 145))
        name = f"demo_{i}.png"
        img.save(OUT / name, optimize=True)
        items.append({"file": name, "caption": f"{title} (демо-заглушка)"})
    (OUT / "works.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Готово: {len(items)} файлов в {OUT}")


if __name__ == "__main__":
    main()
