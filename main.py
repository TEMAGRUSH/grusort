"""Точка входа CLI «умный сортёр папки Загрузки».

Команды:
    run       — демон: следить за watch_dir и раскладывать готовые файлы
    sort-now  — разобрать текущее содержимое папки один раз
    undo [N]  — откатить последние N неотменённых перемещений (по умолчанию 1)
    dry-run   — разовый прогон без перемещений (перекрывает dry_run из конфига)

Запуск: ``python main.py <команда> [--config path]``.
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import TextIO

from config import DEFAULT_CONFIG_NAME, Config, ConfigError, load_config
from history import History
from watcher import DownloadsWatcher, sort_existing

LOGGER = logging.getLogger("sorter")

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(config: Config | None, *, level: int = logging.INFO) -> None:
    """Настроить логи: консоль + файл (если задан ``log_file``).

    Формат: время, уровень, сообщение. Повторный вызов пересобирает обработчики,
    поэтому дублирования строк не будет.
    """
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    console = logging.StreamHandler(stream=_safe_stream())
    console.setFormatter(formatter)
    root.addHandler(console)

    log_file = config.log_file if config else None
    if log_file is not None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
        except OSError as exc:
            LOGGER.warning("Не удалось открыть лог-файл %s: %s", log_file, exc)
        else:
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)


def _safe_stream() -> TextIO:
    """Консольный поток с UTF-8 и без падений на непечатаемых символах."""
    stream = sys.stdout
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
    return stream


def cmd_run(config: Config) -> int:
    """Запустить демон до Ctrl+C."""
    watcher = DownloadsWatcher(config)
    try:
        watcher.start()
        watcher.wait()
    except KeyboardInterrupt:
        LOGGER.info("Получен Ctrl+C, останавливаюсь")
    finally:
        watcher.stop()
    return 0


def cmd_sort_now(config: Config, *, force_dry_run: bool = False) -> int:
    """Разово разобрать папку (для ``sort-now`` и ``dry-run``)."""
    dry_run = True if force_dry_run else config.dry_run
    LOGGER.info("Разовый разбор папки %s (dry_run=%s)", config.watch_dir, dry_run)

    report = sort_existing(config, dry_run=dry_run)

    for category, count in sorted(report.categories.items()):
        LOGGER.info("  %s: %s", category, count)
    LOGGER.info(
        "Итог: файлов %s, %s %s, ошибок %s, пропущено %s",
        report.considered,
        "перемещено бы" if dry_run else "перемещено",
        report.moved,
        report.failed,
        report.skipped,
    )
    return 0 if report.failed == 0 else 1


def cmd_undo(config: Config, count: int) -> int:
    """Откатить последние ``count`` неотменённых перемещений."""
    history = History(config.history_db)
    try:
        results = history.undo_last(count)
    finally:
        history.close()

    if not results:
        LOGGER.info("Нечего отменять: неотменённых перемещений нет")
        return 0

    restored = sum(1 for item in results if item.status == "restored")
    missing = sum(1 for item in results if item.status == "missing")
    failed = sum(1 for item in results if item.status == "failed")
    LOGGER.info(
        "Откат завершён: восстановлено %s, пропущено %s, ошибок %s",
        restored,
        missing,
        failed,
    )
    return 0 if failed == 0 else 1


def _positive_int(raw: str) -> int:
    """argparse-тип для количества откатываемых перемещений."""
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"ожидалось целое число, получено {raw!r}") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("N должно быть >= 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Собрать парсер аргументов со всеми командами."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Умный сортёр папки загрузок: раскладывает готовые файлы по категориям.",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help=f"путь до config.yaml (по умолчанию ./{DEFAULT_CONFIG_NAME})",
    )

    subparsers = parser.add_subparsers(dest="command", required=True, metavar="команда")

    run_parser = subparsers.add_parser(
        "run", help="запустить демон (слежение за папкой)"
    )
    _add_config_option(run_parser)

    sort_parser = subparsers.add_parser(
        "sort-now", help="разобрать текущее содержимое папки один раз"
    )
    _add_config_option(sort_parser)

    undo_parser = subparsers.add_parser(
        "undo", help="отменить последние N перемещений (по умолчанию 1)"
    )
    undo_parser.add_argument(
        "count",
        nargs="?",
        type=_positive_int,
        default=1,
        metavar="N",
        help="сколько последних перемещений откатить (по умолчанию 1)",
    )
    _add_config_option(undo_parser)

    dry_parser = subparsers.add_parser(
        "dry-run", help="разовый прогон без перемещений (перекрывает dry_run из конфига)"
    )
    _add_config_option(dry_parser)

    return parser


def _add_config_option(parser: argparse.ArgumentParser) -> None:
    """Добавить --config и после имени команды (отдельный dest, чтобы не терялся)."""
    parser.add_argument(
        "--config",
        dest="config_sub",
        metavar="PATH",
        default=None,
        help=f"путь до config.yaml (по умолчанию ./{DEFAULT_CONFIG_NAME})",
    )


def main(argv: list[str] | None = None) -> int:
    """Точка входа: разобрать аргументы, загрузить конфиг, выполнить команду."""
    args = build_parser().parse_args(argv)
    config_path = args.config_sub or args.config or DEFAULT_CONFIG_NAME

    try:
        config = load_config(config_path, require_watch_dir=args.command != "undo")
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    setup_logging(config)
    LOGGER.info("Конфиг: %s", config.path)

    if args.command == "run":
        return cmd_run(config)
    if args.command == "sort-now":
        return cmd_sort_now(config)
    if args.command == "dry-run":
        return cmd_sort_now(config, force_dry_run=True)
    if args.command == "undo":
        return cmd_undo(config, args.count)

    LOGGER.error("Неизвестная команда: %s", args.command)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
