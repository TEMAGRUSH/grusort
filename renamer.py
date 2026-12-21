"""Переименование файлов по шаблону из конфига.

Плейсхолдеры шаблона:
    {date}     — дата обработки в формате YYYY-MM-DD
    {name}     — исходное имя без расширения
    {ext}      — расширение без точки (может быть пустым)
    {category} — определённая категория (имя целевой подпапки)

Новое имя всегда вычисляется ДО перемещения: файл сразу переносится в целевую
папку под нужным именем, поэтому промежуточного «двойного» переименования нет.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from classifier import normalize_extension

#: Символы, недопустимые в именах файлов на Windows (на остальных ОС тоже безопасны).
_UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: Зарезервированные имена Windows (без учёта расширения).
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

#: Ограничение на длину имени файла (255 — лимит ФС, оставляем запас).
MAX_NAME_LENGTH = 180

#: Значение, если после очистки от имени ничего не осталось.
FALLBACK_NAME = "file"


def sanitize_filename(name: str, *, max_length: int = MAX_NAME_LENGTH) -> str:
    """Очистить имя файла от недопустимых символов и обрезать до разумной длины.

    Args:
        name: Черновое имя файла (может содержать ``/``, ``:`` и т.п.).
        max_length: Максимальная длина результата в символах.

    Returns:
        Безопасное имя файла (не пустое).
    """
    cleaned = _UNSAFE_CHARS.sub("_", name).strip().rstrip(". ")
    if not cleaned or cleaned in {".", ".."}:
        return FALLBACK_NAME

    stem_path = Path(cleaned)
    stem, suffix = stem_path.stem, stem_path.suffix
    if stem.lower() in _RESERVED_NAMES:
        stem = f"_{stem}"
    if not stem:
        stem = FALLBACK_NAME

    budget = max(max_length - len(suffix), 1)
    if len(stem) > budget:
        stem = stem[:budget].rstrip(". ")
        if not stem:
            stem = FALLBACK_NAME

    return f"{stem}{suffix}"


def split_name(filename: str) -> tuple[str, str]:
    """Разделить имя файла на (имя без расширения, расширение без точки)."""
    path = Path(filename)
    return path.stem, normalize_extension(path.suffix)


def build_name(
    filename: str,
    category: str,
    template: str,
    *,
    when: datetime | None = None,
) -> str:
    """Построить новое имя файла по шаблону.

    Args:
        filename: Исходное имя файла (например, ``report.final.PDF``).
        category: Категория файла, подставляется в ``{category}``.
        template: Шаблон, уже провалидированный в :mod:`config`.
        when: Момент времени для ``{date}`` (по умолчанию — сейчас).

    Returns:
        Безопасное имя файла (без пути).
    """
    stem, extension = split_name(filename)
    moment = when or datetime.now()
    rendered = template.format(
        date=moment.strftime("%Y-%m-%d"),
        name=stem,
        ext=extension,
        category=category,
    )
    return sanitize_filename(rendered)


class Renamer:
    """Обёртка над шаблоном переименования из конфига."""

    def __init__(self, enabled: bool, template: str) -> None:
        self._enabled = enabled
        self._template = template

    @property
    def enabled(self) -> bool:
        """Включено ли переименование."""
        return self._enabled

    @property
    def template(self) -> str:
        """Текущий шаблон."""
        return self._template

    def apply(
        self,
        filename: str,
        category: str,
        *,
        when: datetime | None = None,
    ) -> str | None:
        """Вернуть новое имя файла или ``None``, если переименование выключено."""
        if not self._enabled:
            return None
        return build_name(filename, category, self._template, when=when)
