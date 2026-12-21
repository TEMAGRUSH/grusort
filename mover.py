"""Перемещение файлов в целевую подпапку, разрешение коллизий, запись истории.

Модуль не глотает ошибки ФС: при проблеме (файл занят, нет прав) поднимается
``OSError``, а решение «залогировать и продолжить» принимает вызывающий код
(демон или разовый прогон). Так одна ошибка файла не роняет процесс.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # импорт только для типов: history сам импортирует mover
    from history import History

#: Предохранитель от бесконечного подбора имени.
MAX_COLLISION_ATTEMPTS = 10_000


@dataclass(frozen=True, slots=True)
class MoveOutcome:
    """Результат обработки одного файла."""

    src: Path
    dst: Path
    dry_run: bool
    renamed_from: str | None = None

    @property
    def moved(self) -> bool:
        """True, если файл действительно перемещён (а не только показан)."""
        return not self.dry_run


def unique_path(target: Path) -> Path:
    """Вернуть свободный путь: ``name.ext`` -> ``name_1.ext``, ``name_2.ext``, ...

    Args:
        target: Желаемый путь назначения.

    Returns:
        Свободный путь (может совпадать с ``target``, если он не занят).

    Raises:
        OSError: если свободное имя не нашлось за ``MAX_COLLISION_ATTEMPTS`` попыток.
    """
    if not target.exists():
        return target

    stem, suffix = target.stem, target.suffix
    for index in range(1, MAX_COLLISION_ATTEMPTS):
        candidate = target.parent / f"{stem}_{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise OSError(f"Не удалось подобрать свободное имя для {target}")


def move_file(
    src: Path,
    dst_dir: Path,
    *,
    new_name: str | None = None,
    dry_run: bool = False,
    history: "History | None" = None,
) -> MoveOutcome:
    """Переместить файл в ``dst_dir`` (с опциональным переименованием).

    Args:
        src: Исходный файл.
        dst_dir: Целевая папка (создаётся при необходимости).
        new_name: Новое имя файла; ``None`` — оставить исходное.
        dry_run: Только рассчитать путь, ничего не перемещать и не создавать.
        history: Хранилище истории; при ``None`` перемещение не записывается.

    Returns:
        :class:`MoveOutcome` с фактическим путём назначения.

    Raises:
        FileNotFoundError: исходного файла нет (или это не файл).
        OSError: файл занят, нет прав, ошибка ФС.
    """
    source = Path(src)
    if not source.is_file():
        raise FileNotFoundError(f"Файл не найден: {source}")

    target = unique_path(Path(dst_dir) / (new_name or source.name))
    renamed_from = source.name if new_name and new_name != source.name else None

    if dry_run:
        return MoveOutcome(src=source, dst=target, dry_run=True, renamed_from=renamed_from)

    Path(dst_dir).mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))

    if history is not None:
        history.add_move(str(source), str(target))

    return MoveOutcome(src=source, dst=target, dry_run=False, renamed_from=renamed_from)
