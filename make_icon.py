"""Эмблема GRUSORT: PNG для интерфейса/README и многоразмерный icon.ico для exe.

Знак — монограмма «G» на скруглённой плитке с диагональным градиентом.
Рисуется геометрией (Pillow), поэтому остаётся чёткой на 16–32 px.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024
RADIUS = 236
TOP = (108, 92, 255)
BOTTOM = (59, 47, 196)
WHITE = (255, 255, 255, 255)

# Геометрия знака
CENTER = (512, 498)
OUTER = 336
INNER = 206
GAP_START = -22
GAP_END = 30


def diagonal_gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    """Диагональный градиент слева-сверху вправо-вниз."""
    base = Image.new("RGB", (size, size))
    pixels = base.load()
    for y in range(size):
        for x in range(size):
            ratio = (x + y) / (2 * (size - 1))
            pixels[x, y] = tuple(
                int(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3)
            )
    return base


def rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def build_mark() -> Image.Image:
    """Собрать эмблему 1024×1024 с прозрачным фоном вокруг плитки."""
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    canvas.paste(diagonal_gradient(SIZE, TOP, BOTTOM).convert("RGBA"), (0, 0), rounded_mask(SIZE, RADIUS))

    # Кольцо «G»: белый диск с вырезанной серединой и разрывом справа.
    ring = Image.new("L", (SIZE, SIZE), 0)
    draw = ImageDraw.Draw(ring)
    cx, cy = CENTER
    draw.ellipse((cx - OUTER, cy - OUTER, cx + OUTER, cy + OUTER), fill=255)
    draw.ellipse((cx - INNER, cy - INNER, cx + INNER, cy + INNER), fill=0)
    draw.pieslice(
        (cx - OUTER - 2, cy - OUTER - 2, cx + OUTER + 2, cy + OUTER + 2),
        start=GAP_START, end=GAP_END, fill=0,
    )

    # Перекладина: справа от центра до внешнего края кольца.
    bar_height = 118
    draw.rectangle(
        (cx - 22, cy - bar_height // 2, cx + OUTER, cy + bar_height // 2), fill=255
    )

    canvas.paste(Image.new("RGBA", (SIZE, SIZE), WHITE), (0, 0), ring)
    return canvas


def main() -> None:
    assets = Path(__file__).with_name("assets")
    assets.mkdir(exist_ok=True)

    mark = build_mark()
    mark.save(assets / "logo.png")

    # Иконка приложения: несколько размеров, чтобы Windows брала подходящий.
    mark.save(
        assets / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    # Логотип для сайдбара и превью для README.
    mark.resize((96, 96), Image.Resampling.LANCZOS).save(assets / "logo-96.png")
    mark.resize((256, 256), Image.Resampling.LANCZOS).save(assets / "logo-256.png")

    print("icon.ico:", (assets / "icon.ico").stat().st_size // 1024, "KB")
    print("logo.png:", (assets / "logo.png").stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
