"""New cases on a subject that is already shared stay hidden until the admin shares them."""

from sqlalchemy import select


def test_new_cases_wait_until_shared(admin_client, student_client):
    from casebook.db import session_scope
    from casebook.models import Case, Subject
    from casebook.services.cases import new_case
    from casebook.services.course import current_course
    from tests.test_casegen import fake_case

    admin_client.post("/admin/subjects/2.7/approve")  # earlier tests leave unshared cases behind
    with session_scope() as db:
        subject = db.scalar(select(Subject).where(Subject.code == "2.7"))
        assert subject.status == "approved"
        day = current_course(db).current_day
        data = fake_case(9001).model_dump()
        for n, q in enumerate(data["questions"], start=1):
            q["n"], q["expected"] = n, None
        case = new_case(day, data, idx=max(c.idx for c in day.cases) + 1)
        db.add(case)
        db.flush()
        case_id, day_n = case.id, day.n

    try:
        home = student_client.get(f"/student?subject=2.7&day={day_n}").text
        assert "Company 9001" not in home
        assert student_client.get(f"/student/cases/{case_id}").status_code == 404

        page = admin_client.get(f"/admin/subjects/2.7?day={day_n}").text
        assert "Share 1 new case" in page and "Not shared yet" in page
        assert "not shared with students yet" in admin_client.get("/admin").text
        assert "Share 1 new case with students?" in admin_client.get("/admin/subjects/2.7/approve").text

        admin_client.post("/admin/subjects/2.7/approve")
        assert "Company 9001" in student_client.get(f"/student?subject=2.7&day={day_n}").text
        assert "Share 1 new case" not in admin_client.get(f"/admin/subjects/2.7?day={day_n}").text
    finally:
        with session_scope() as db:
            db.delete(db.get(Case, case_id))
