"""Слежение за папкой загрузок с debounce по стабильности размера.

Идея debounce: событие watchdog только добавляет файл в очередь отложенных
проверок. Отдельный поток раз в секунду смотрит на размер файла; пока размер
меняется — таймер стабильности перезапускается. Файл считается готовым, когда
его размер не менялся ``debounce_seconds`` секунд. Только после этого файл
классифицируется и перемещается.

Дополнительно:
    * подпапки игнорируются (наблюдение не рекурсивное + проверка родителя);
    * временные расширения (.crdownload, .part, .tmp, .download) игнорируются;
    * ошибка одного файла логируется и не роняет демон (до 5 попыток на файл).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from classifier import Classifier, is_temporary
from config import Config
from history import History
from mover import MoveOutcome, move_file
from renamer import Renamer
from rules import RuleEngine

LOGGER = logging.getLogger(__name__)

#: Период опроса отложенных файлов (сек).
POLL_INTERVAL_SECONDS = 1.0

#: Сколько раз пробовать переместить занятый файл, прежде чем сдаться.
MAX_MOVE_ATTEMPTS = 5


@dataclass(slots=True)
class _Pending:
    """Файл, ожидающий стабилизации размера."""

    path: Path
    size: int
    last_change: float
    attempts: int = 0


@dataclass(slots=True)
class SortReport:
    """Итоги разового прогона по папке."""

    considered: int = 0
    moved: int = 0
    failed: int = 0
    skipped: int = 0
    categories: dict[str, int] = field(default_factory=dict)


def process_file(
    path: str | Path,
    config: Config,
    classifier: RuleEngine,
    renamer: Renamer,
    history: History | None,
    *,
    dry_run: bool,
) -> MoveOutcome | None:
    """Обработать один файл: определить категорию, переименовать, переместить.

    Args:
        path: Файл в корне watch_dir.
        config: Конфигурация (нужна папка watch_dir).
        classifier: Классификатор по расширению.
        renamer: Переименователь по шаблону.
        history: История перемещений; ``None`` — не записывать (dry-run).
        dry_run: Только показать, что было бы сделано.

    Returns:
        :class:`MoveOutcome` или ``None``, если файл пропущен (временный/исчез).

    Raises:
        OSError: проблемы ФС (занят, нет прав) — обрабатывает вызывающий код.
    """
    source = Path(path)
    if is_temporary(source.name):
        LOGGER.debug("Пропуск временного файла: %s", source.name)
        return None
    if not source.is_file():
        LOGGER.debug("Пропуск (уже не файл): %s", source)
        return None
    if _key(source.parent) != _key(config.watch_dir):
        # Страховка: файлы внутри папок категорий не трогаем даже при лишних событиях.
        LOGGER.debug("Пропуск файла вне корня папки: %s", source)
        return None

    category = classifier.classify(source)
    new_name = renamer.apply(source.name, category)
    target_dir = config.watch_dir / category

    outcome = move_file(
        source,
        target_dir,
        new_name=new_name,
        dry_run=dry_run,
        history=None if dry_run else history,
    )

    if outcome.renamed_from:
        LOGGER.info("Переименование: %s -> %s", outcome.renamed_from, outcome.dst.name)

    if dry_run:
        LOGGER.info(
            "[dry-run] %s -> %s/%s", source.name, category, outcome.dst.name
        )
    else:
        LOGGER.info("Перемещено: %s -> %s/%s", source.name, category, outcome.dst.name)

    return outcome


class _DebounceHandler(FileSystemEventHandler):
    """Передаёт пути новых/изменённых файлов в общий колбэк watcher-а."""

    def __init__(self, callback: Callable[[Path], None]) -> None:
        self._callback = callback

    def on_created(self, event: FileSystemEvent) -> None:
        self._dispatch(event, getattr(event, "src_path", None))

    def on_modified(self, event: FileSystemEvent) -> None:
        self._dispatch(event, getattr(event, "src_path", None))

    def on_moved(self, event: FileSystemEvent) -> None:
        # Браузеры часто пишут в .crdownload и затем переименовывают файл.
        self._dispatch(event, getattr(event, "dest_path", None))

    def on_closed(self, event: FileSystemEvent) -> None:  # pragma: no cover - зависит от ОС
        self._dispatch(event, getattr(event, "src_path", None))

    def _dispatch(self, event: FileSystemEvent, raw_path: str | None) -> None:
        if getattr(event, "is_directory", False) or not raw_path:
            return
        try:
            self._callback(Path(raw_path))
        except Exception:  # колбэк не должен ломать поток наблюдателя
            LOGGER.exception("Ошибка обработки события для %s", raw_path)


class DownloadsWatcher:
    """Демон: следит за watch_dir и раскладывает готовые файлы по категориям."""

    def __init__(self, config: Config, *, dry_run: bool | None = None) -> None:
        self._config = config
        self._dry_run = config.dry_run if dry_run is None else dry_run
        self._classifier = RuleEngine(config.rules, Classifier(config.categories))
        self._renamer = Renamer(config.rename.enabled, config.rename.template)
        # В dry-run история не нужна: база даже не создаётся.
        self._history: History | None = (
            None if self._dry_run else History(config.history_db)
        )
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._observer: Observer | None = None
        self._worker: threading.Thread | None = None
        self._root = config.watch_dir

    # --------------------------------------------------------------- жизненный цикл
    def start(self) -> None:
        """Запустить наблюдение и поток проверки стабильности."""
        self._root.mkdir(parents=True, exist_ok=True)
        observer = Observer()
        observer.schedule(
            _DebounceHandler(self._on_event), str(self._root), recursive=False
        )
        observer.daemon = True
        observer.start()
        self._observer = observer

        self._worker = threading.Thread(
            target=self._worker_loop, name="sorter-debounce", daemon=True
        )
        self._worker.start()
        LOGGER.info(
            "Наблюдение запущено: %s (debounce=%s c, dry_run=%s)",
            self._root,
            self._config.debounce_seconds,
            self._dry_run,
        )

    def wait(self) -> None:
        """Блокироваться, пока не вызван :meth:`stop` (или Ctrl+C снаружи)."""
        while not self._stop.is_set():
            time.sleep(0.5)

    def stop(self) -> None:
        """Остановить потоки и закрыть историю (идемпотентно)."""
        if self._stop.is_set():
            return
        self._stop.set()

        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        if self._worker is not None:
            self._worker.join(timeout=5)
            self._worker = None

        with self._lock:
            self._pending.clear()
        if self._history is not None:
            self._history.close()
            self._history = None
        LOGGER.info("Наблюдение остановлено")

    # -------------------------------------------------------------------- события
    def _on_event(self, path: Path) -> None:
        """Зарегистрировать событие ФС: файл попадает в очередь debounce."""
        if not _same_dir(path.parent, self._root):
            return  # подпапки и чужие пути не трогаем
        if path.is_dir():
            return
        if is_temporary(path.name):
            LOGGER.debug("Игнорирую временный файл: %s", path.name)
            return

        try:
            size = path.stat().st_size
        except OSError:
            return  # файл уже исчез/недоступен — нечего ждать

        key = _key(path)
        now = time.monotonic()
        with self._lock:
            pending = self._pending.get(key)
            if pending is None:
                self._pending[key] = _Pending(path=path, size=size, last_change=now)
            elif pending.size != size:
                pending.size = size
                pending.last_change = now

    # -------------------------------------------------------------- debounce-цикл
    def _worker_loop(self) -> None:
        while not self._stop.wait(POLL_INTERVAL_SECONDS):
            try:
                ready = self._collect_ready(time.monotonic())
            except Exception:  # поток не должен умирать
                LOGGER.exception("Сбой в цикле проверки стабильности")
                continue
            for pending in ready:
                self._handle_ready(pending)

    def _collect_ready(self, now: float) -> list[_Pending]:
        """Забрать из очереди файлы, чей размер стабилен достаточно долго."""
        ready: list[_Pending] = []
        with self._lock:
            for key, pending in list(self._pending.items()):
                try:
                    size = pending.path.stat().st_size
                except OSError:
                    self._pending.pop(key, None)
                    LOGGER.debug("Файл исчез до обработки: %s", pending.path)
                    continue
                if size != pending.size:
                    pending.size = size
                    pending.last_change = now
                    continue
                if now - pending.last_change >= self._config.debounce_seconds:
                    ready.append(pending)
                    self._pending.pop(key, None)
        return ready

    def _handle_ready(self, pending: _Pending) -> None:
        """Обработать стабильный файл; при ошибке ФС — повторить позже."""
        try:
            process_file(
                pending.path,
                self._config,
                self._classifier,
                self._renamer,
                self._history,
                dry_run=self._dry_run,
            )
        except FileNotFoundError:
            LOGGER.debug("Файл исчез до перемещения: %s", pending.path)
        except OSError as exc:
            self._reschedule(pending, exc)
        except Exception:
            LOGGER.exception("Неожиданная ошибка при обработке %s", pending.path)

    def _reschedule(self, pending: _Pending, exc: OSError) -> None:
        """Вернуть файл в очередь (ограниченное число попыток)."""
        pending.attempts += 1
        if pending.attempts >= MAX_MOVE_ATTEMPTS:
            LOGGER.error(
                "Не удалось переместить %s после %s попыток: %s",
                pending.path,
                pending.attempts,
                exc,
            )
            return
        pending.last_change = time.monotonic()
        with self._lock:
            self._pending[_key(pending.path)] = pending
        LOGGER.warning(
            "Ошибка перемещения %s (%s); повтор %s/%s",
            pending.path,
            exc,
            pending.attempts,
            MAX_MOVE_ATTEMPTS,
        )


def sort_existing(config: Config, *, dry_run: bool) -> SortReport:
    """Разово разобрать текущее содержимое watch_dir (без наблюдения).

    Обрабатываются только файлы в корне папки: подпапки не трогаются, поэтому
    повторный запуск не создаёт рекурсии и не перемешивает уже разложенное.
    """
    classifier = RuleEngine(config.rules, Classifier(config.categories))
    renamer = Renamer(config.rename.enabled, config.rename.template)
    report = SortReport()
    # В dry-run база истории не создаётся и не пишется.
    history: History | None = None if dry_run else History(config.history_db)

    try:
        entries = sorted(
            (item for item in config.watch_dir.iterdir() if item.is_file()),
            key=lambda item: item.name.lower(),
        )
        for entry in entries:
            if is_temporary(entry.name):
                LOGGER.debug("Пропуск временного файла: %s", entry.name)
                report.skipped += 1
                continue
            report.considered += 1
            try:
                outcome = process_file(
                    entry, config, classifier, renamer, history, dry_run=dry_run
                )
            except FileNotFoundError:
                LOGGER.debug("Файл исчез до перемещения: %s", entry)
                report.skipped += 1
                continue
            except OSError as exc:
                LOGGER.error("Не удалось обработать %s: %s", entry, exc)
                report.failed += 1
                continue

            if outcome is None:
                report.skipped += 1
                continue
            report.moved += 1
            category = outcome.dst.parent.name
            report.categories[category] = report.categories.get(category, 0) + 1
    finally:
        if history is not None:
            history.close()

    return report


def _key(path: Path) -> str:
    """Ключ очереди: регистронезависимый на Windows/macOS."""
    return os.path.normcase(os.path.abspath(str(path)))


def _same_dir(left: Path, right: Path) -> bool:
    """Сравнить папки с учётом регистронезависимых ФС."""
    return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(
        os.path.abspath(str(right))
    )
