from sqlalchemy import select


def _days():
    from casebook.db import session_scope
    from casebook.services.course import current_course, neighbour_days

    with session_scope() as db:
        course = current_course(db)
        today = course.current_day
        _, after = neighbour_days(db, course)
        return today.id, today.n, after.id, after.n, today.subject.code


def _set_today(day_id):
    from casebook.db import session_scope
    from casebook.services.course import current_course

    with session_scope() as db:
        current_course(db).current_day_id = day_id


def test_admin_moves_students_to_next_day(admin_client, student_client):
    today_id, today_n, next_id, next_n, code = _days()
    try:
        assert f"Today’s topic is Day {today_n}" in student_client.get("/student").text

        r = admin_client.post("/admin/today", data={"day_id": next_id}, headers={"HX-Request": "true"})
        assert r.status_code == 200 and "HX-Location" in r.headers

        page = student_client.get("/student").text
        assert f"Today’s topic is Day {next_n}" in page and f"Today’s topic · Day {next_n} of" in page
        assert "Move to" in admin_client.get("/admin").text
    finally:
        _set_today(today_id)


def test_subject_page_offers_make_today(admin_client):
    _, today_n, _, next_n, code = _days()
    assert "Students are on this day" in admin_client.get(f"/admin/subjects/{code}?day={today_n}").text
    assert "Make this today" in admin_client.get(f"/admin/subjects/{code}?day={next_n}").text


def test_gap_day_cannot_be_today(admin_client):
    from casebook.db import session_scope
    from casebook.models import Day

    with session_scope() as db:
        gap = db.scalar(select(Day).where(Day.is_gap.is_(True)))
        gap_id = gap.id if gap else None
    if gap_id is not None:
        assert admin_client.post("/admin/today", data={"day_id": gap_id}).status_code == 404
