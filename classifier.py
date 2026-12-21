"""Определение категории файла по его расширению.

Правило простое: расширение (регистронезависимо) ищется в карте, собранной из
секции ``categories`` конфига. Если расширения нет в карте — категория ``other``.
Имя категории одновременно является именем целевой подпапки внутри watch_dir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

#: Расширения незавершённых загрузок — такие файлы не трогаем никогда.
TEMP_EXTENSIONS: frozenset[str] = frozenset(
    {".crdownload", ".part", ".tmp", ".download"}
)

#: Категория по умолчанию для неизвестных расширений.
OTHER_CATEGORY = "other"

#: Служебные файлы, которые создаёт SQLite рядом с базой истории.
_SQLITE_SIDECARS: frozenset[str] = frozenset({".db-wal", ".db-shm", ".db-journal"})

#: Префикс временных lock-файлов Microsoft Office (``~$Отчёт.docx``).
_OFFICE_LOCK_PREFIX = "~$"


def normalize_extension(extension: str) -> str:
    """Привести расширение к каноническому виду: без точки, в нижнем регистре."""
    return extension.strip().lower().lstrip(".")


def is_temporary(name: str) -> bool:
    """True, если файл временный и его нельзя трогать.

    Кроме расширений незавершённых загрузок отбрасываются lock-файлы Office
    (``~$...``): они открыты редактором и перемещать их нельзя.
    """
    if name.startswith(_OFFICE_LOCK_PREFIX):
        return True
    lowered = name.lower()
    if lowered.endswith(tuple(TEMP_EXTENSIONS)):
        return True
    return any(lowered.endswith(suffix) for suffix in _SQLITE_SIDECARS)


def build_extension_map(
    categories: Mapping[str, Iterable[str]],
) -> dict[str, str]:
    """Построить карту «расширение -> категория» из секции categories."""
    mapping: dict[str, str] = {}
    for category, extensions in categories.items():
        for extension in extensions:
            key = normalize_extension(extension)
            if not key:
                continue
            # Первое вхождение выигрывает: порядок ключей в YAML сохраняется.
            mapping.setdefault(key, category)
    return mapping


class Classifier:
    """Классификатор файлов по расширению."""

    def __init__(self, categories: Mapping[str, Iterable[str]]) -> None:
        self._map = build_extension_map(categories)

    @property
    def extension_map(self) -> Mapping[str, str]:
        """Копия карты «расширение -> категория» (для тестов и логов)."""
        return dict(self._map)

    def classify(self, filename: str | Path) -> str:
        """Вернуть категорию файла по расширению (``other`` при промахе)."""
        suffix = Path(filename).suffix
        if not suffix:
            return OTHER_CATEGORY
        return self._map.get(normalize_extension(suffix), OTHER_CATEGORY)
