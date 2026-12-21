from sqlalchemy import select


def _neha_id():
    from casebook.db import session_scope
    from casebook.models import User

    with session_scope() as db:
        return db.scalar(select(User).where(User.email == "neha.pillai@casebook.local")).id


def test_progress_numbers(seeded):
    from casebook.db import session_scope
    from casebook.services import progress

    with session_scope() as db:
        ranking = progress.class_ranking(db)
        assert ranking and all(r.avg is None or 0 <= r.avg <= 20 for r in ranking)
        averaged = [r.avg for r in ranking if r.avg is not None]
        assert averaged == sorted(averaged, reverse=True)  # best first, students without marks last
        scores = progress.student_scores(db, _neha_id())
        assert [s.day.seq for s in scores] == sorted(s.day.seq for s in scores)
        for share in progress.criterion_shares(scores):
            assert 0 <= share.pct <= 100


def test_student_page(admin_client):
    sid = _neha_id()
    r = admin_client.get(f"/admin/students/{sid}")
    assert r.status_code == 200
    assert "Score by day" in r.text and "Marks earned by criterion" in r.text and "Answers" in r.text
    assert "Neha Pillai" in r.text
    assert admin_client.get("/admin/students/999999").status_code == 404


def test_roster_links_to_student(admin_client):
    r = admin_client.get("/admin/students")
    assert f'href="/admin/students/{_neha_id()}"' in r.text


def test_overview_class_charts(admin_client):
    r = admin_client.get("/admin")
    assert r.status_code == 200
    assert "Class average by day" in r.text and "Students by average" in r.text


def test_kind_of_falls_back_to_label():
    from casebook.services.progress import kind_of

    assert kind_of({"kind": "method", "label": "Working"}) == "method"
    assert kind_of({"label": "Reasoning"}) == "reasoning"
    assert kind_of({"label": "Budget split"}) == "other"
