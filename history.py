"""История перемещений в SQLite и откат (undo).

Схема строго по требованиям::

    moves(id INTEGER PRIMARY KEY, src TEXT, dst TEXT, ts TEXT, undone INTEGER DEFAULT 0)

Соединение открывается один раз и используется из нескольких потоков
(поток watchdog + поток CLI), поэтому доступ сериализован блокировкой, а
соединение создаётся с ``check_same_thread=False``.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from mover import unique_path

LOGGER = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS moves (
    id     INTEGER PRIMARY KEY,
    src    TEXT NOT NULL,
    dst    TEXT NOT NULL,
    ts     TEXT NOT NULL,
    undone INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_moves_undone ON moves (undone, id DESC);
"""

UndoStatus = Literal["restored", "missing", "failed"]


@dataclass(frozen=True, slots=True)
class MoveRecord:
    """Строка таблицы moves."""

    id: int
    src: str
    dst: str
    ts: str
    undone: int


@dataclass(frozen=True, slots=True)
class UndoResult:
    """Результат отката одного перемещения."""

    record: MoveRecord
    status: UndoStatus
    message: str
    restored_to: Path | None = None


class History:
    """Хранилище перемещений и операция отката."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ запись
    def add_move(self, src: str | Path, dst: str | Path, *, ts: str | None = None) -> int:
        """Записать перемещение и вернуть его id."""
        timestamp = ts or datetime.now().isoformat(timespec="seconds")
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    "INSERT INTO moves (src, dst, ts, undone) VALUES (?, ?, ?, 0)",
                    (str(src), str(dst), timestamp),
                )
            return int(cursor.lastrowid)

    def mark_undone(self, move_id: int) -> None:
        """Пометить перемещение как отменённое."""
        with self._lock:
            with self._conn:
                self._conn.execute("UPDATE moves SET undone = 1 WHERE id = ?", (move_id,))

    # ------------------------------------------------------------------ чтение
    def pending_moves(self, limit: int) -> list[MoveRecord]:
        """Последние ``limit`` неотменённых перемещений (свежие — первыми)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, src, dst, ts, undone FROM moves "
                "WHERE undone = 0 ORDER BY id DESC LIMIT ?",
                (max(int(limit), 0),),
            ).fetchall()
        return [MoveRecord(**_row_to_dict(row)) for row in rows]

    def pending_count(self) -> int:
        """Сколько неотменённых перемещений в истории."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM moves WHERE undone = 0"
            ).fetchone()
        return int(row["c"]) if row else 0

    def get(self, move_id: int) -> MoveRecord | None:
        """Вернуть запись по id (для диагностики/тестов)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id, src, dst, ts, undone FROM moves WHERE id = ?", (move_id,)
            ).fetchone()
        return MoveRecord(**_row_to_dict(row)) if row else None

    def recent_moves(self, limit: int = 500) -> list[MoveRecord]:
        """Последние ``limit`` перемещений — и отменённые, и активные (для таблицы)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, src, dst, ts, undone FROM moves ORDER BY id DESC LIMIT ?",
                (max(int(limit), 0),),
            ).fetchall()
        return [MoveRecord(**_row_to_dict(row)) for row in rows]

    def count_moves(self) -> int:
        """Общее число записей в истории."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM moves").fetchone()
        return int(row["c"]) if row else 0

    def stats_by_category(self) -> list[tuple[str, int]]:
        """Сколько файлов ушло в каждую категорию (по имени папки назначения)."""
        with self._lock:
            rows = self._conn.execute("SELECT dst FROM moves").fetchall()
        counter: Counter[str] = Counter()
        for row in rows:
            folder = Path(str(row["dst"])).parent.name
            counter[folder or "?"] += 1
        return counter.most_common()

    def stats_by_day(self, days: int = 7) -> list[tuple[str, int]]:
        """Количество перемещений по дням за последние ``days`` дней (включая пустые)."""
        days = max(int(days), 1)
        start = (date.today() - timedelta(days=days - 1)).isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT substr(ts, 1, 10) AS d, COUNT(*) AS c FROM moves "
                "WHERE substr(ts, 1, 10) >= ? GROUP BY d ORDER BY d",
                (start,),
            ).fetchall()
        counts = {str(row["d"]): int(row["c"]) for row in rows}
        result: list[tuple[str, int]] = []
        for offset in range(days):
            day = (date.today() - timedelta(days=days - 1 - offset)).isoformat()
            result.append((day, counts.get(day, 0)))
        return result

    # -------------------------------------------------------------------- undo
    def undo_last(self, count: int = 1) -> list[UndoResult]:
        """Откатить последние ``count`` неотменённых перемещений.

        Для каждой записи файл возвращается из ``dst`` в ``src``. Если исходное
        имя занято, добавляется суффикс ``_1``, ``_2``, ... Если файла в ``dst``
        уже нет — запись пропускается (``undone`` остаётся 0), о чём сообщается
        вызывающему коду.

        Args:
            count: Сколько последних перемещений откатить (>= 1).

        Returns:
            Список результатов по каждой затронутой записи.
        """
        if count < 1:
            raise ValueError("count должен быть >= 1")

        results: list[UndoResult] = []
        for record in self.pending_moves(count):
            results.append(self._undo_one(record))
        return results

    def undo_move(self, move_id: int) -> UndoResult | None:
        """Откатить одно конкретное перемещение по id (для таблицы истории).

        Returns:
            :class:`UndoResult` или ``None``, если записи нет либо она уже отменена.
        """
        record = self.get(move_id)
        if record is None or record.undone:
            return None
        return self._undo_one(record)

    def _undo_one(self, record: MoveRecord) -> UndoResult:
        """Откатить одно перемещение, не поднимая исключений наружу."""
        dst = Path(record.dst)
        src = Path(record.src)

        if not dst.is_file():
            message = f"файл не найден, пропущено: {dst}"
            LOGGER.warning("undo #%s: %s", record.id, message)
            return UndoResult(record=record, status="missing", message=message)

        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            target = unique_path(src)
            shutil.move(str(dst), str(target))
            self.mark_undone(record.id)
        except OSError as exc:
            message = f"не удалось вернуть {dst} -> {src}: {exc}"
            LOGGER.error("undo #%s: %s", record.id, message)
            return UndoResult(record=record, status="failed", message=message)

        message = f"{dst} -> {target}"
        LOGGER.info("undo #%s: %s", record.id, message)
        return UndoResult(
            record=record, status="restored", message=message, restored_to=target
        )

    # ------------------------------------------------------------- управление
    def close(self) -> None:
        """Закрыть соединение с БД."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "History":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()


def _row_to_dict(row: sqlite3.Row) -> dict[str, object]:
    """Привести sqlite3.Row к kwargs для :class:`MoveRecord`."""
    return {
        "id": int(row["id"]),
        "src": str(row["src"]),
        "dst": str(row["dst"]),
        "ts": str(row["ts"]),
        "undone": int(row["undone"]),
    }
