"""Классификация по расширению и определение временных файлов."""

from __future__ import annotations

from classifier import OTHER_CATEGORY, Classifier, build_extension_map, is_temporary


def test_classify_is_case_insensitive() -> None:
    classifier = Classifier({"documents": ["PDF", ".docx"], "images": ["png"]})

    assert classifier.classify("report.PDF") == "documents"
    assert classifier.classify("report.DocX") == "documents"
    assert classifier.classify("shot.PNG") == "images"


def test_unknown_and_missing_extension_go_to_other() -> None:
    classifier = Classifier({"documents": ["pdf"]})

    assert classifier.classify("archive.xyz") == OTHER_CATEGORY
    assert classifier.classify("README") == OTHER_CATEGORY


def test_build_extension_map_keeps_first_category() -> None:
    mapping = build_extension_map({"documents": ["pdf"], "books": ["PDF"]})

    assert mapping == {"pdf": "documents"}


def test_temporary_files() -> None:
    for name in ("movie.mp4.crdownload", "data.part", "x.tmp", "y.download", "~$Отчёт.docx"):
        assert is_temporary(name), name
    for name in ("movie.mp4", "notes.txt", "screenshot.png"):
        assert not is_temporary(name), name
