"""Валидация config.yaml, включая новые поля (правила, лимит, тема)."""

from __future__ import annotations

from pathlib import Path

import pytest

from config import ConfigError, load_config
from rules import MB


def write_config(tmp_path: Path, body: str) -> Path:
    watch = tmp_path / "downloads"
    watch.mkdir(exist_ok=True)
    path = tmp_path / "config.yaml"
    text = body.replace("__WATCH__", watch.as_posix()).replace(
        "__DB__", (tmp_path / "history.db").as_posix()
    )
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\ncategories: {documents: [pdf]}\n')

    config = load_config(path)

    assert config.debounce_seconds == 4
    assert config.dry_run is False
    assert config.sort_on_start is True
    assert config.sort_on_start_limit == 500
    assert config.theme == "light"
    assert config.rules == ()


def test_rules_parsed_with_priority_and_sizes(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        """watch_dir: "__WATCH__"
categories: {documents: [pdf], video: [mp4]}
rules:
  - category: shots
    patterns: ["screenshot*"]
  - category: video
    min_size_mb: 200
  - category: archives
    older_than_days: 30
""",
    )

    config = load_config(path)

    assert [rule.category for rule in config.rules] == ["shots", "video", "archives"]
    assert config.rules[1].min_size == 200 * MB
    assert config.rules[2].older_than_days == 30


def test_rule_without_conditions_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        'watch_dir: "__WATCH__"\ncategory: x\nrules:\n  - category: shots\n',
    )

    with pytest.raises(ConfigError):
        load_config(path)


def test_rule_size_order_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        """watch_dir: "__WATCH__"
rules:
  - category: big
    min_size_mb: 500
    max_size_mb: 100
""",
    )

    with pytest.raises(ConfigError):
        load_config(path)


def test_theme_validation(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\ntheme: blue\n')

    with pytest.raises(ConfigError):
        load_config(path)


def test_negative_limit_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\nsort_on_start_limit: -5\n')

    with pytest.raises(ConfigError):
        load_config(path)


def test_move_limit_zero_means_autosort_off(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\nsort_on_start_limit: 0\n')

    assert load_config(path).sort_on_start_limit == 0


def test_missing_watch_dir_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "no_such_folder_xyz"\n')

    with pytest.raises(ConfigError):
        load_config(path)


def test_bad_template_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        'watch_dir: "__WATCH__"\nrename: {enabled: true, template: "{nope}.{ext}"}\n',
    )

    with pytest.raises(ConfigError):
        load_config(path)


def test_debounce_must_be_int(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\ndebounce_seconds: true\n')

    with pytest.raises(ConfigError):
        load_config(path)


def test_duplicate_extension_keeps_first(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = write_config(
        tmp_path,
        'watch_dir: "__WATCH__"\ncategories: {documents: [pdf], books: [PDF]}\n',
    )

    config = load_config(path)

    assert config.categories["documents"] == ("pdf",)
    assert config.categories["books"] == ()
    assert "pdf" in caplog.text


def test_category_with_path_separator_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, 'watch_dir: "__WATCH__"\ncategories: {"a/b": [pdf]}\n')

    with pytest.raises(ConfigError):
        load_config(path)
