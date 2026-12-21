"""Генерация assets/icon.ico для exe и ярлыка (нужен Pillow, только на этапе сборки)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024
TOP = (99, 91, 255)
BOTTOM = (67, 56, 202)
WHITE = (255, 255, 255, 255)


def rounded_mask(size: int, radius: int) -> Image.Image:
    """Маска скруглённого квадрата."""
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def vertical_gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    """Вертикальный градиент."""
    gradient = Image.new("RGB", (1, size))
    for y in range(size):
        ratio = y / max(size - 1, 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3))
        gradient.putpixel((0, y), color)
    return gradient.resize((size, size), Image.Resampling.NEAREST)


def build_icon(path: Path) -> None:
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    background = vertical_gradient(SIZE, TOP, BOTTOM).convert("RGBA")
    canvas.paste(background, (0, 0), rounded_mask(SIZE, 232))

    draw = ImageDraw.Draw(canvas)
    # стрелка вниз
    draw.rounded_rectangle((452, 236, 572, 560), radius=40, fill=WHITE)
    draw.polygon([(368, 536), (656, 536), (512, 742)], fill=WHITE)
    # лоток
    draw.rounded_rectangle((300, 790, 724, 866), radius=38, fill=WHITE)

    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    canvas.resize((256, 256), Image.Resampling.LANCZOS).save(path.with_name("icon_preview.png"))
    print("icon:", path)


if __name__ == "__main__":
    build_icon(Path(__file__).with_name("assets") / "icon.ico")
