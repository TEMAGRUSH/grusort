"""Загрузка и валидация config.yaml.

Модуль только читает YAML, приводит значения к нужным типам и проверяет их
корректность. Любая проблема с конфигом поднимает ConfigError с понятным
сообщением, чтобы CLI завершился с кодом 2, а демон не стартовал "наугад".
"""

from __future__ import annotations

import logging
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

from rules import MB, Rule

LOGGER = logging.getLogger(__name__)

DEFAULT_CONFIG_NAME = "config.yaml"
DEFAULT_TEMPLATE = "{date}_{name}.{ext}"
DEFAULT_DEBOUNCE_SECONDS = 4
DEFAULT_HISTORY_DB = "~/.downloads_sorter/history.db"
DEFAULT_SORT_LIMIT = 500

#: Плейсхолдеры, допустимые в rename.template.
ALLOWED_PLACEHOLDERS = frozenset({"date", "name", "ext", "category"})

#: Известные ключи верхнего уровня (нужно, чтобы предупреждать об опечатках).
KNOWN_KEYS = frozenset(
    {
        "watch_dir",
        "categories",
        "rename",
        "debounce_seconds",
        "dry_run",
        "sort_on_start",
        "sort_on_start_limit",
        "theme",
        "rules",
        "log_file",
        "history_db",
    }
)


class ConfigError(Exception):
    """Ошибка чтения или валидации конфигурации."""


@dataclass(frozen=True, slots=True)
class RenameConfig:
    """Секция rename из конфига."""

    enabled: bool = False
    template: str = DEFAULT_TEMPLATE


@dataclass(frozen=True, slots=True)
class Config:
    """Провалидированная конфигурация с абсолютными путями."""

    path: Path
    watch_dir: Path
    categories: Mapping[str, tuple[str, ...]]
    rename: RenameConfig
    debounce_seconds: int
    dry_run: bool
    sort_on_start: bool
    sort_on_start_limit: int
    theme: str
    rules: tuple[Rule, ...]
    log_file: Path | None
    history_db: Path


def load_config(
    path: str | Path = DEFAULT_CONFIG_NAME,
    *,
    require_watch_dir: bool = True,
) -> Config:
    """Прочитать и провалидировать YAML-конфиг.

    Args:
        path: Путь до config.yaml (относительный считается от текущей папки).
        require_watch_dir: Проверять ли существование watch_dir. Для ``undo``
            проверка отключена: откат работает и при удалённой папке загрузок.

    Raises:
        ConfigError: файл отсутствует, YAML битый или значения некорректны.
    """
    config_path = Path(path).expanduser()
    if not config_path.is_absolute():
        config_path = (Path.cwd() / config_path).resolve()
    if not config_path.is_file():
        raise ConfigError(f"Файл конфигурации не найден: {config_path}")

    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:  # нет прав, файл занят и т.п.
        raise ConfigError(f"Не удалось прочитать {config_path}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Некорректный YAML в {config_path}: {exc}") from exc

    if raw is None:
        raise ConfigError(f"Конфигурация пуста: {config_path}")
    if not isinstance(raw, Mapping):
        raise ConfigError("Корневой элемент config.yaml должен быть словарём")

    base_dir = config_path.parent
    unknown = set(raw) - KNOWN_KEYS
    if unknown:
        LOGGER.warning(
            "Неизвестные ключи конфига игнорируются: %s", ", ".join(sorted(unknown))
        )

    if "watch_dir" not in raw:
        raise ConfigError("Обязательное поле 'watch_dir' отсутствует в конфиге")

    watch_dir = _resolve_path(raw["watch_dir"], base_dir, "watch_dir")
    if require_watch_dir:
        if not watch_dir.exists():
            raise ConfigError(f"Папка watch_dir не существует: {watch_dir}")
        if not watch_dir.is_dir():
            raise ConfigError(f"watch_dir не является папкой: {watch_dir}")

    categories = _parse_categories(raw.get("categories", {}))
    rename = _parse_rename(raw.get("rename"))
    debounce_seconds = _parse_int(
        raw.get("debounce_seconds", DEFAULT_DEBOUNCE_SECONDS),
        "debounce_seconds",
        minimum=0,
    )
    dry_run = _parse_bool(raw.get("dry_run", False), "dry_run")
    sort_on_start = _parse_bool(raw.get("sort_on_start", True), "sort_on_start")
    sort_on_start_limit = _parse_int(
        raw.get("sort_on_start_limit", DEFAULT_SORT_LIMIT),
        "sort_on_start_limit",
        minimum=0,
    )
    theme = _parse_theme(raw.get("theme", "light"))
    rules = _parse_rules(raw.get("rules"))
    log_file = _resolve_optional_path(raw.get("log_file"), base_dir, "log_file")
    history_db = _resolve_path(
        raw.get("history_db", DEFAULT_HISTORY_DB), base_dir, "history_db"
    )

    if history_db == watch_dir:
        raise ConfigError("history_db не может совпадать с папкой watch_dir")

    return Config(
        path=config_path,
        watch_dir=watch_dir,
        categories=categories,
        rename=rename,
        debounce_seconds=debounce_seconds,
        dry_run=dry_run,
        sort_on_start=sort_on_start,
        sort_on_start_limit=sort_on_start_limit,
        theme=theme,
        rules=rules,
        log_file=log_file,
        history_db=history_db,
    )


def _resolve_path(value: Any, base_dir: Path, field_name: str) -> Path:
    """Привести значение к абсолютному пути (``~`` и относительные — от конфига)."""
    if isinstance(value, Path):
        raw = str(value)
    elif isinstance(value, str):
        raw = value
    else:
        raise ConfigError(f"Поле '{field_name}' должно быть строкой с путём")

    cleaned = raw.strip()
    if not cleaned:
        raise ConfigError(f"Поле '{field_name}' не может быть пустым")

    result = Path(cleaned).expanduser()
    if not result.is_absolute():
        result = base_dir / result
    return result.resolve()


def _resolve_optional_path(value: Any, base_dir: Path, field_name: str) -> Path | None:
    """То же, что :func:`_resolve_path`, но допускает null/пустую строку."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _resolve_path(value, base_dir, field_name)


def _parse_categories(value: Any) -> dict[str, tuple[str, ...]]:
    """Разобрать секцию categories в отображение «категория -> расширения»."""
    if value is None:
        LOGGER.warning("Секция categories отсутствует: все файлы попадут в 'other'")
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError("Секция 'categories' должна быть словарём «категория: [расширения]»")
    if not value:
        LOGGER.warning("Секция categories пуста: все файлы попадут в 'other'")

    result: dict[str, tuple[str, ...]] = {}
    owner: dict[str, str] = {}

    for raw_category, raw_extensions in value.items():
        if not isinstance(raw_category, str):
            raise ConfigError(f"Имя категории должно быть строкой, получено: {raw_category!r}")
        category = raw_category.strip()
        _validate_category_name(category)

        if isinstance(raw_extensions, str):
            raw_extensions = [raw_extensions]
        if not isinstance(raw_extensions, Iterable):
            raise ConfigError(
                f"Категория '{category}': ожидался список расширений, получено {raw_extensions!r}"
            )

        extensions: list[str] = []
        for item in raw_extensions:
            if not isinstance(item, str):
                raise ConfigError(
                    f"Категория '{category}': расширение должно быть строкой, получено {item!r}"
                )
            extension = item.strip().lower().lstrip(".")
            if not extension:
                raise ConfigError(f"Категория '{category}': пустое расширение в списке")
            if any(ch in extension for ch in "/\\ "):
                raise ConfigError(
                    f"Категория '{category}': некорректное расширение {item!r}"
                )
            if extension in owner and owner[extension] != category:
                LOGGER.warning(
                    "Расширение '%s' указано в категориях '%s' и '%s'; используется '%s'",
                    extension,
                    owner[extension],
                    category,
                    owner[extension],
                )
                continue
            owner[extension] = category
            if extension not in extensions:
                extensions.append(extension)

        result[category] = tuple(extensions)

    return result


def _validate_category_name(category: str) -> None:
    """Категория становится именем подпапки, поэтому запрещаем разделители пути."""
    if not category:
        raise ConfigError("Имя категории не может быть пустым")
    if category in {".", ".."}:
        raise ConfigError(f"Недопустимое имя категории: {category!r}")
    if any(ch in category for ch in ("/", "\\")) or ":" in category:
        raise ConfigError(
            f"Имя категории '{category}' не должно содержать разделители пути"
        )
    if category != category.strip() or category.endswith("."):
        raise ConfigError(f"Некорректное имя категории: {category!r}")


def _parse_theme(value: Any) -> str:
    """Тема оформления: light или dark."""
    if value is None:
        return "light"
    if not isinstance(value, str):
        raise ConfigError("Поле 'theme' должно быть строкой: light или dark")
    theme = value.strip().lower()
    if theme not in {"light", "dark"}:
        raise ConfigError(f"Неизвестная тема {value!r}: допустимы light и dark")
    return theme


def _parse_rules(value: Any) -> tuple[Rule, ...]:
    """Разобрать список правил классификации (порядок = приоритет)."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError("Секция 'rules' должна быть списком правил")

    rules: list[Rule] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            raise ConfigError(f"Правило #{index}: ожидался словарь")
        unknown = set(item) - {
            "category", "title", "patterns", "extensions",
            "min_size_mb", "max_size_mb", "older_than_days",
        }
        if unknown:
            LOGGER.warning(
                "Правило #%s: неизвестные ключи игнорируются: %s",
                index, ", ".join(sorted(map(str, unknown))),
            )

        category = item.get("category")
        if not isinstance(category, str) or not category.strip():
            raise ConfigError(f"Правило #{index}: не задана категория")
        category = category.strip()
        _validate_category_name(category)

        title = item.get("title") or ""
        if not isinstance(title, str):
            raise ConfigError(f"Правило #{index}: title должен быть строкой")

        patterns = _parse_string_list(item.get("patterns"), f"правило #{index}.patterns")
        extensions = tuple(
            ext.strip().lower().lstrip(".")
            for ext in _parse_string_list(item.get("extensions"), f"правило #{index}.extensions")
            if ext.strip()
        )

        min_size = _parse_optional_mb(item.get("min_size_mb"), f"правило #{index}.min_size_mb")
        max_size = _parse_optional_mb(item.get("max_size_mb"), f"правило #{index}.max_size_mb")
        if min_size is not None and max_size is not None and min_size > max_size:
            raise ConfigError(f"Правило #{index}: min_size_mb больше max_size_mb")

        older = item.get("older_than_days")
        if older is not None:
            older = _parse_int(older, f"правило #{index}.older_than_days", minimum=0)

        rule = Rule(
            category=category,
            title=title.strip(),
            patterns=tuple(pattern.strip() for pattern in patterns if pattern.strip()),
            extensions=extensions,
            min_size=min_size,
            max_size=max_size,
            older_than_days=older,
        )
        if not rule.has_conditions:
            raise ConfigError(
                f"Правило #{index} ({category}): нужно хотя бы одно условие — "
                "patterns, extensions, min_size_mb, max_size_mb или older_than_days"
            )
        rules.append(rule)

    return tuple(rules)


def _parse_string_list(value: Any, field_name: str) -> list[str]:
    """Список строк; одиночная строка тоже допускается."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Iterable):
        items = list(value)
        for item in items:
            if not isinstance(item, str):
                raise ConfigError(f"{field_name}: элементы должны быть строками")
        return items
    raise ConfigError(f"{field_name}: ожидался список строк")


def _parse_optional_mb(value: Any, field_name: str) -> int | None:
    """Размер в мегабайтах (число) -> байты."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field_name}: ожидалось число мегабайт")
    if value < 0:
        raise ConfigError(f"{field_name}: размер не может быть отрицательным")
    return int(float(value) * MB)


def _parse_rename(value: Any) -> RenameConfig:
    """Разобрать секцию rename и проверить шаблон."""
    if value is None:
        return RenameConfig()
    if not isinstance(value, Mapping):
        raise ConfigError("Секция 'rename' должна быть словарём {enabled: bool, template: str}")

    unknown = set(value) - {"enabled", "template"}
    if unknown:
        LOGGER.warning(
            "Неизвестные ключи в rename игнорируются: %s", ", ".join(sorted(map(str, unknown)))
        )

    enabled = _parse_bool(value.get("enabled", False), "rename.enabled")
    template = value.get("template", DEFAULT_TEMPLATE)
    if not isinstance(template, str) or not template.strip():
        raise ConfigError("rename.template должен быть непустой строкой")
    _validate_template(template.strip())
    return RenameConfig(enabled=enabled, template=template.strip())


def _validate_template(template: str) -> None:
    """Проверить, что в шаблоне только поддерживаемые плейсхолдеры."""
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ConfigError(f"Некорректный шаблон переименования {template!r}: {exc}") from exc

    for _literal, field_name, _spec, _conversion in parsed:
        if field_name is None:
            continue
        if field_name not in ALLOWED_PLACEHOLDERS:
            allowed = ", ".join("{%s}" % name for name in sorted(ALLOWED_PLACEHOLDERS))
            raise ConfigError(
                f"Шаблон {template!r}: неизвестный плейсхолдер {{{field_name}}}. "
                f"Доступны: {allowed}"
            )

    try:
        template.format(date="1970-01-01", name="n", ext="txt", category="c")
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"Некорректный шаблон переименования {template!r}: {exc}") from exc


def _parse_int(value: Any, field_name: str, *, minimum: int | None = None) -> int:
    """Привести значение к int с проверкой нижней границы."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"Поле '{field_name}' должно быть целым числом, получено {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"Поле '{field_name}' должно быть >= {minimum}, получено {value}")
    return value


def _parse_bool(value: Any, field_name: str) -> bool:
    """Строгая проверка булева поля (YAML сам разбирает true/false)."""
    if isinstance(value, bool):
        return value
    raise ConfigError(f"Поле '{field_name}' должно быть true или false, получено {value!r}")
