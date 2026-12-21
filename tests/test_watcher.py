"""Разбор одного файла: правила, временные файлы, подпапки, dry-run."""

from __future__ import annotations

from pathlib import Path

from classifier import Classifier
from config import Config, load_config
from history import History
from renamer import Renamer
from rules import RuleEngine
from watcher import process_file


def build_config(tmp_path: Path, extra: str = "") -> Config:
    watch = tmp_path / "downloads"
    watch.mkdir(exist_ok=True)
    path = tmp_path / "config.yaml"
    path.write_text(
        f"""watch_dir: "{watch.as_posix()}"
categories:
  documents: [pdf, txt]
  images: [png]
rename:
  enabled: false
  template: "{{date}}_{{name}}.{{ext}}"
debounce_seconds: 0
log_file: null
history_db: "{(tmp_path / 'history.db').as_posix()}"
{extra}
""",
        encoding="utf-8",
    )
    return load_config(path)


def engine(config: Config) -> RuleEngine:
    return RuleEngine(config.rules, Classifier(config.categories))


def run(config: Config, path: Path, history: History | None = None, dry_run: bool = False):
    return process_file(
        path, config, engine(config), Renamer(False, "{date}_{name}.{ext}"), history,
        dry_run=dry_run,
    )


def test_file_goes_to_category(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    history = History(config.history_db)
    source = config.watch_dir / "report.pdf"
    source.write_text("x", encoding="utf-8")

    outcome = run(config, source, history)

    assert outcome is not None
    assert (config.watch_dir / "documents" / "report.pdf").exists()
    assert history.count_moves() == 1
    history.close()


def test_temporary_file_is_skipped(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    source = config.watch_dir / "movie.mp4.crdownload"
    source.write_text("x", encoding="utf-8")

    assert run(config, source) is None
    assert source.exists()


def test_file_inside_subfolder_is_skipped(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    nested = config.watch_dir / "documents" / "old.pdf"
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_text("x", encoding="utf-8")

    assert run(config, nested) is None
    assert nested.exists()


def test_dry_run_keeps_file_and_history(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    history = History(config.history_db)
    source = config.watch_dir / "report.pdf"
    source.write_text("x", encoding="utf-8")

    outcome = run(config, source, history, dry_run=True)

    assert outcome is not None and outcome.dry_run is True
    assert source.exists()
    assert history.count_moves() == 0
    history.close()


def test_rule_category_used(tmp_path: Path) -> None:
    config = build_config(
        tmp_path,
        extra='rules:\n  - category: shots\n    patterns: ["screenshot*"]\n',
    )
    history = History(config.history_db)
    source = config.watch_dir / "screenshot_2026.png"
    source.write_text("x", encoding="utf-8")

    outcome = run(config, source, history)

    assert outcome is not None
    assert outcome.dst.parent.name == "shots"
    history.close()


def test_missing_file_returns_none(tmp_path: Path) -> None:
    config = build_config(tmp_path)

    assert run(config, config.watch_dir / "ghost.pdf") is None
