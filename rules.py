"""Правила классификации: маски имён, размер и возраст файла.

Правила проверяются по порядку, первое совпадение выигрывает. Если не подошло
ни одно правило — работает обычная классификация по расширению из ``categories``.
Так «скриншоты» можно увести в отдельную папку, а большие видео — в ``video``,
не заводя десятки расширений.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from classifier import Classifier, normalize_extension

MB = 1024 * 1024

_SECONDS_IN_DAY = 86_400.0


def human_size(size: int | None) -> str:
    """Размер в удобном виде: 512 КБ, 3.4 МБ, 1.2 ГБ."""
    if size is None:
        return "—"
    if size >= 1024 * MB:
        return f"{size / (1024 * MB):.1f} ГБ"
    if size >= MB:
        return f"{size / MB:.0f} МБ"
    if size >= 1024:
        return f"{size / 1024:.0f} КБ"
    return f"{size} Б"


@dataclass(frozen=True, slots=True)
class Rule:
    """Одно правило: набор условий (И) и категория назначения."""

    category: str
    title: str = ""
    patterns: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    min_size: int | None = None
    max_size: int | None = None
    older_than_days: int | None = None

    @property
    def has_conditions(self) -> bool:
        """Есть ли хоть одно условие (правило без условий бессмысленно)."""
        return bool(
            self.patterns
            or self.extensions
            or self.min_size is not None
            or self.max_size is not None
            or self.older_than_days is not None
        )

    def matches(
        self,
        path: str | Path,
        *,
        size: int | None = None,
        mtime: float | None = None,
    ) -> bool:
        """Подходит ли файл под правило.

        Args:
            path: Путь или имя файла.
            size: Размер в байтах, если уже известен (иначе берётся из ФС).
            mtime: Время изменения (unix), если уже известно.
        """
        target = Path(path)
        if self.extensions:
            if normalize_extension(target.suffix) not in self.extensions:
                return False

        if self.patterns:
            name = target.name.lower()
            if not any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in self.patterns):
                return False

        if self.min_size is not None or self.max_size is not None:
            actual = size
            if actual is None:
                try:
                    actual = target.stat().st_size
                except OSError:
                    return False
            if self.min_size is not None and actual < self.min_size:
                return False
            if self.max_size is not None and actual > self.max_size:
                return False

        if self.older_than_days is not None:
            stamp = mtime
            if stamp is None:
                try:
                    stamp = target.stat().st_mtime
                except OSError:
                    return False
            age_days = (datetime.now().timestamp() - stamp) / _SECONDS_IN_DAY
            if age_days < self.older_than_days:
                return False

        return True

    def describe(self) -> str:
        """Человекочитаемое условие для таблицы в настройках."""
        parts: list[str] = []
        if self.extensions:
            parts.append("расширения: " + ", ".join(self.extensions))
        if self.patterns:
            parts.append("маски: " + ", ".join(self.patterns))
        if self.min_size is not None:
            parts.append(f"от {human_size(self.min_size)}")
        if self.max_size is not None:
            parts.append(f"до {human_size(self.max_size)}")
        if self.older_than_days is not None:
            parts.append(f"старше {self.older_than_days} дн.")
        return "; ".join(parts) if parts else "без условий"

    def label(self) -> str:
        """Название правила для интерфейса."""
        return self.title or self.category


class RuleEngine:
    """Правила + запасная классификация по расширению."""

    def __init__(self, rules: Sequence[Rule], fallback: Classifier) -> None:
        self._rules = tuple(rules)
        self._fallback = fallback

    @property
    def rules(self) -> tuple[Rule, ...]:
        """Правила в порядке проверки."""
        return self._rules

    def classify(
        self,
        path: str | Path,
        *,
        size: int | None = None,
        mtime: float | None = None,
    ) -> str:
        """Вернуть категорию файла: первое подходящее правило или расширение."""
        target = Path(path)
        if self._rules and (size is None or mtime is None):
            try:
                stat = target.stat()
            except OSError:
                stat = None
            if stat is not None:
                size = stat.st_size if size is None else size
                mtime = stat.st_mtime if mtime is None else mtime

        for rule in self._rules:
            if rule.matches(target, size=size, mtime=mtime):
                return rule.category
        return self._fallback.classify(target.name)
