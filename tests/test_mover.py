"""Перемещение, коллизии имён и dry-run."""

from __future__ import annotations

from pathlib import Path

import pytest

from mover import MoveOutcome, move_file, unique_path


def test_move_creates_target_dir(tmp_path: Path) -> None:
    source = tmp_path / "a.pdf"
    source.write_text("x", encoding="utf-8")

    outcome = move_file(source, tmp_path / "documents")

    assert isinstance(outcome, MoveOutcome)
    assert outcome.dst == tmp_path / "documents" / "a.pdf"
    assert outcome.dst.exists()
    assert not source.exists()


def test_collisions_get_suffix(tmp_path: Path) -> None:
    target_dir = tmp_path / "documents"
    target_dir.mkdir()
    (target_dir / "report.pdf").write_text("first", encoding="utf-8")

    first = tmp_path / "report.pdf"
    first.write_text("second", encoding="utf-8")
    outcome = move_file(first, target_dir)

    assert outcome.dst.name == "report_1.pdf"

    second = tmp_path / "report.pdf"
    second.write_text("third", encoding="utf-8")
    assert move_file(second, target_dir).dst.name == "report_2.pdf"


def test_unique_path_returns_same_when_free(tmp_path: Path) -> None:
    assert unique_path(tmp_path / "free.txt") == tmp_path / "free.txt"


def test_dry_run_moves_nothing(tmp_path: Path) -> None:
    source = tmp_path / "a.pdf"
    source.write_text("x", encoding="utf-8")
    outcome = move_file(source, tmp_path / "documents", dry_run=True)

    assert outcome.dry_run is True
    assert source.exists()
    assert not (tmp_path / "documents").exists()


def test_rename_is_applied_during_move(tmp_path: Path) -> None:
    source = tmp_path / "a.pdf"
    source.write_text("x", encoding="utf-8")

    outcome = move_file(source, tmp_path / "documents", new_name="2026-12-21_a.pdf")

    assert outcome.dst.name == "2026-12-21_a.pdf"
    assert outcome.renamed_from == "a.pdf"


def test_missing_source_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        move_file(tmp_path / "nope.pdf", tmp_path / "documents")
