from sqlalchemy import select

from tests.conftest import make_pdf


def _day9_case(db):
    from casebook.models import Case, Day, Subject
    return db.scalar(select(Case).join(Day).join(Subject).where(Subject.code == "2.7", Day.n == 9))


def test_home_starts_on_today_and_lists_shared_days(student_client):
    r = student_client.get("/student")
    assert r.status_code == 200
    assert "Today’s topic is Day 9" in r.text and "Case for this topic" in r.text
    assert "Lincoln Electric" in r.text
    # Every shared day is open, later ones too; 2.8 is not shared, so it isn't listed.
    assert "Fringe Benefits" in r.text and "Labor Legislations" not in r.text


def test_unshared_case_is_hidden(student_client):
    from datetime import datetime

    from casebook.db import session_scope
    from casebook.models import Case, Day, Subject

    with session_scope() as db:
        later = db.scalar(select(Case).join(Day).join(Subject).where(Subject.code == "2.7", Day.n == 12))
        later_id, shared = later.id, later.shared_at
        later.shared_at = None
    try:
        assert student_client.get(f"/student/cases/{later_id}").status_code == 404
    finally:
        with session_scope() as db:
            db.get(Case, later_id).shared_at = shared or datetime.now()

    assert student_client.get(f"/student/cases/{later_id}").status_code == 200


def test_template_download(student_client):
    from casebook.db import session_scope

    with session_scope() as db:
        case_id = _day9_case(db).id
    r = student_client.get(f"/student/cases/{case_id}/template.docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_upload_states_and_submit_one_answer_per_case(student_client, tmp_path):
    from casebook.db import session_scope
    from casebook.models import Case, Submission

    with session_scope() as db:
        case_id = _day9_case(db).id

    scan = make_pdf(tmp_path / "scan.pdf", image_only=True)
    r = student_client.post(f"/student/cases/{case_id}/check", files={"file": ("scan.pdf", scan.read_bytes(), "application/pdf")})
    assert "We can’t read this PDF" in r.text and "looks like a scan" in r.text

    missing = make_pdf(tmp_path / "missing.pdf", ["Q1 Fixed salary is base pay.\nQ2 45 + 24 + 20 = 89, bonus Rs 8,900\nQ4 Publish the weights."])
    r = student_client.post(f"/student/cases/{case_id}/check", files={"file": ("neha_day9.pdf", missing.read_bytes(), "application/pdf")})
    assert "We couldn’t find Q3" in r.text and "Submit anyway" in r.text

    good = make_pdf(tmp_path / "good.pdf", ["Q1 Fixed salary is regular base pay while this depends on results.\n"
                                            "Q2 Score = 45 + 24 + 20 = 89 points. Bonus = 10,000 x 89% = Rs 8,900.\n"
                                            "Q3 Machine breakdowns are outside the supervisor's control.\n"
                                            "Q4 Publish the weights and an example calculation."])
    r = student_client.post(f"/student/cases/{case_id}/check", files={"file": ("neha_day9.pdf", good.read_bytes(), "application/pdf")})
    assert "Typed text found" in r.text
    token = r.text.split('name="token" value="')[1].split('"')[0]
    r = student_client.post(f"/student/cases/{case_id}/submit", data={"token": token, "name": "neha_day9.pdf"})
    assert "Answer received" in r.text
    assert 'hx-trigger="every 3s"' in r.text  # the panel updates itself while the AI marks
    r = student_client.get(f"/student/cases/{case_id}/panel")
    assert "Answer received" in r.text and 'hx-trigger="every 3s"' in r.text
    from casebook.models import User

    with session_scope() as db:
        neha = db.scalar(select(User).where(User.email == "neha.pillai@casebook.local"))
        sub = db.scalar(select(Submission).where(Submission.case_id == case_id, Submission.student_id == neha.id))
        assert sub.status == "submitted" and sub.pages == 1 and "8,900" in sub.extracted_text

    # This case takes one answer, but the other cases of the day stay open.
    r = student_client.post(f"/student/cases/{case_id}/check", files={"file": ("again.pdf", good.read_bytes(), "application/pdf")})
    assert "already submitted" in r.text
    with session_scope() as db:
        case = db.get(Case, case_id)
        others = [c.id for c in case.day.cases if c.id != case_id and c.shared_at is not None]
        day_n, code = case.day.n, case.day.subject.code
    home = student_client.get(f"/student?subject={code}&day={day_n}").text
    assert "being marked" in home
    for other in others:
        assert f'href="/student/cases/{other}"' in home
    if others:
        r = student_client.post(f"/student/cases/{others[0]}/check", files={"file": ("other.pdf", good.read_bytes(), "application/pdf")})
        assert "Typed text found" in r.text
