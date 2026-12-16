from casebook.services.pdf import check_answer_pdf, split_answers
from tests.conftest import make_pdf


def test_typed_pdf_with_all_headings(tmp_path):
    body = "Q1\nWe should pay by output.\nQ2\nBecause it links pay to results.\nQ3\n45 + 24 + 20 = 89 points\nQ4\nPilot it first."
    check = check_answer_pdf(make_pdf(tmp_path / "a.pdf", [body]))
    assert not check.is_scanned
    assert check.headings_found == [1, 2, 3, 4]
    assert check.missing_headings == []
    assert check.ok


def test_missing_heading_is_reported(tmp_path):
    body = "Q1\nAnswer one.\nQ2\nAnswer two.\nQ4\nAnswer four."
    check = check_answer_pdf(make_pdf(tmp_path / "b.pdf", [body]))
    assert check.missing_headings == [3]
    assert not check.ok


def test_image_only_pdf_is_scanned(tmp_path):
    check = check_answer_pdf(make_pdf(tmp_path / "c.pdf", image_only=True))
    assert check.is_scanned


def test_not_a_pdf(tmp_path):
    bad = tmp_path / "d.pdf"
    bad.write_bytes(b"hello")
    check = check_answer_pdf(bad)
    assert check.error


def test_split_answers_by_heading():
    text = "Name: Neha\nQ1. First\nmore\nQuestion 2: Second\nQ3) Third\nQ4 - Fourth"
    answers = split_answers(text)
    assert answers[1] == "First\nmore"
    assert answers[2] == "Second"
    assert answers[3] == "Third"
    assert answers[4] == "Fourth"


def test_split_answers_missing_gets_empty():
    answers = split_answers("Q1 a\nQ2 b\nQ4 d")
    assert answers[3] == ""
