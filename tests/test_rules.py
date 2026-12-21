"""Правила: маски, размер, возраст и приоритет."""

from __future__ import annotations

import os
import time
from pathlib import Path

from classifier import Classifier
from rules import MB, Rule, RuleEngine, human_size


def make_engine(*rules: Rule) -> RuleEngine:
    fallback = Classifier({"images": ["png"], "video": ["mp4"], "documents": ["pdf"]})
    return RuleEngine(rules, fallback)


def test_pattern_rule_wins_over_extension() -> None:
    engine = make_engine(Rule(category="screenshots", patterns=("screenshot*",)))

    assert engine.classify("screenshot_2026.png") == "screenshots"
    assert engine.classify("photo.png") == "images"


def test_pattern_is_case_insensitive() -> None:
    engine = make_engine(Rule(category="screenshots", patterns=("Screen Shot*",)))

    assert engine.classify("screen shot 1.png") == "screenshots"


def test_size_rule(tmp_path: Path) -> None:
    engine = make_engine(Rule(category="bigvideo", min_size=10 * MB))
    small = tmp_path / "clip.mp4"
    small.write_bytes(b"0" * 1024)
    big = tmp_path / "movie.mp4"
    big.write_bytes(b"0" * (11 * MB))

    assert engine.classify(small) == "video"
    assert engine.classify(big) == "bigvideo"


def test_age_rule(tmp_path: Path) -> None:
    engine = make_engine(Rule(category="archives", older_than_days=30))
    fresh = tmp_path / "new.zip"
    fresh.write_bytes(b"x")

    old = tmp_path / "old.zip"
    old.write_bytes(b"x")
    stamp = time.time() - 40 * 86_400
    os.utime(old, (stamp, stamp))

    assert engine.classify(fresh) == "other"
    assert engine.classify(old) == "archives"


def test_extensions_inside_rule(tmp_path: Path) -> None:
    engine = make_engine(Rule(category="documents", extensions=("pdf",)))

    assert engine.classify("report.pdf") == "documents"
    assert engine.classify("report.pdf", size=0) == "documents"


def test_first_matching_rule_wins() -> None:
    engine = make_engine(
        Rule(category="first", patterns=("same*",)),
        Rule(category="second", patterns=("same*",)),
    )

    assert engine.classify("same.png") == "first"


def test_fallback_without_rules() -> None:
    engine = make_engine()

    assert engine.classify("photo.png") == "images"


def test_describe_and_human_size() -> None:
    rule = Rule(category="video", min_size=200 * MB, patterns=("clip*",))

    assert "от 200 МБ" in rule.describe()
    assert "маски" in rule.describe()
    assert human_size(2 * 1024) == "2 КБ"
    assert human_size(5 * MB) == "5 МБ"
    assert human_size(None) == "—"
