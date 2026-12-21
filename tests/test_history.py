"""История перемещений: запись, откат, статистика."""

from __future__ import annotations

from pathlib import Path

from history import History


def make_history(tmp_path: Path) -> History:
    return History(tmp_path / "history.db")


def add_pair(tmp_path: Path, history: History, name: str = "a.pdf") -> tuple[Path, Path]:
    src = tmp_path / "downloads" / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("data", encoding="utf-8")
    dst = tmp_path / "downloads" / "documents" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.replace(dst)
    history.add_move(src, dst, ts="2026-12-21T12:00:00")
    return src, dst


def test_add_and_count(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    add_pair(tmp_path, history)

    assert history.count_moves() == 1
    assert history.pending_count() == 1
    history.close()


def test_undo_last_restores_file(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    src, dst = add_pair(tmp_path, history)

    results = history.undo_last(1)

    assert results[0].status == "restored"
    assert src.exists() and not dst.exists()
    assert history.pending_count() == 0
    history.close()


def test_undo_last_many(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        add_pair(tmp_path, history, name)

    results = history.undo_last(2)

    assert [item.status for item in results] == ["restored", "restored"]
    assert history.pending_count() == 1
    history.close()


def test_undo_reports_missing_file(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    _src, dst = add_pair(tmp_path, history)
    dst.unlink()

    results = history.undo_last(1)

    assert results[0].status == "missing"
    assert history.pending_count() == 1  # запись осталась активной
    history.close()


def test_undo_move_by_id(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    src, dst = add_pair(tmp_path, history)
    record = history.recent_moves(1)[0]

    result = history.undo_move(record.id)

    assert result is not None and result.status == "restored"
    assert src.exists()
    assert history.undo_move(record.id) is None  # повторный откат невозможен
    history.close()


def test_undo_does_not_overwrite_existing_file(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    src, _dst = add_pair(tmp_path, history)
    src.write_text("new download with same name", encoding="utf-8")

    result = history.undo_last(1)

    assert result[0].status == "restored"
    assert result[0].restored_to is not None
    assert result[0].restored_to.name == "a_1.pdf"
    history.close()


def test_stats(tmp_path: Path) -> None:
    history = make_history(tmp_path)
    add_pair(tmp_path, history, "a.pdf")
    add_pair(tmp_path, history, "b.png")
    history.mark_undone(1)

    by_category = dict(history.stats_by_category())
    by_day = dict(history.stats_by_day(3))

    assert by_category["documents"] == 2
    assert by_day["2026-12-21"] == 2
    history.close()
