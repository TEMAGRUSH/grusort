"""Шаблон переименования и очистка имён."""

from __future__ import annotations

from datetime import datetime

from renamer import Renamer, build_name, sanitize_filename


def test_template_placeholders() -> None:
    when = datetime(2026, 12, 21, 10, 30)

    name = build_name("Report final.PDF", "documents", "{date}_{category}_{name}.{ext}", when=when)

    assert name == "2026-12-21_documents_Report final.pdf"


def test_missing_extension_has_no_trailing_dot() -> None:
    when = datetime(2026, 1, 2)

    assert build_name("README", "other", "{date}_{name}.{ext}", when=when) == "2026-01-02_README"


def test_unsafe_characters_are_replaced() -> None:
    assert sanitize_filename('a<b>c:"d/e?.pdf') == "a_b_c__d_e_.pdf"


def test_reserved_windows_names() -> None:
    assert sanitize_filename("CON.txt") == "_CON.txt"


def test_long_names_are_truncated() -> None:
    result = sanitize_filename("x" * 400 + ".pdf")

    assert len(result) <= 180
    assert result.endswith(".pdf")


def test_renamer_respects_enabled_flag() -> None:
    disabled = Renamer(False, "{date}_{name}.{ext}")
    enabled = Renamer(True, "{category}_{name}.{ext}")

    assert disabled.apply("a.pdf", "documents") is None
    assert enabled.apply("a.pdf", "documents") == "documents_a.pdf"
