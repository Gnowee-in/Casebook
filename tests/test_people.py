"""Student results, admin overview and the students roster."""

from sqlalchemy import select


def test_results_list_and_detail_marks_seen(student_client):
    from casebook.db import session_scope
    from casebook.models import Submission, User

    r = student_client.get("/student/results")
    assert r.status_code == 200 and "Subject average" in r.text and "New · read" in r.text
    with session_scope() as db:
        neha = db.scalar(select(User).where(User.email == "neha.pillai@casebook.local"))
        unseen = db.scalar(select(Submission).where(Submission.student_id == neha.id, Submission.status == "confirmed",
                                                    Submission.seen_at.is_(None)))
        sub_id = unseen.id
    r = student_client.get(f"/student/results/{sub_id}")
    assert r.status_code == 200 and "Confirmed by your teacher" in r.text and "Teacher’s note" in r.text
    with session_scope() as db:
        assert db.get(Submission, sub_id).seen_at is not None


def test_results_are_private(student_client):
    from casebook.db import session_scope
    from casebook.models import Submission, User

    with session_scope() as db:
        arjun = db.scalar(select(User).where(User.email == "arjun.mehta@casebook.local"))
        other = db.scalar(select(Submission).where(Submission.student_id == arjun.id))
        other_id = other.id
    assert student_client.get(f"/student/results/{other_id}").status_code == 404
    assert student_client.get(f"/student/submissions/{other_id}/pdf").status_code == 404


def test_overview(admin_client):
    r = admin_client.get("/admin")
    assert r.status_code == 200
    for text in ("Subjects shared", "Course progress", "Marks to confirm", "Active AI rules", "Today for students",
                 "Not shared with students yet", "Needs attention", "Recent activity"):
        assert text in r.text


def test_students_search_add_and_invite(admin_client):
    from casebook.db import session_scope
    from casebook.models import User

    r = admin_client.get("/admin/students?q=neha")
    assert r.status_code == 200 and "Neha Pillai" in r.text and "Arjun Mehta" not in r.text

    r = admin_client.post("/admin/students", data={"name": "Rohan Das", "email": "Rohan.Das@Example.com",
                                                   "batch": "2026 batch"})
    assert r.status_code == 200 and "Email isn’t set up" in r.text
    link = r.text.split('aria-label="Invite link for Rohan Das"')[0].rsplit('value="', 1)[1].split('"')[0]
    token = link.rsplit("/invite/", 1)[1]
    with session_scope() as db:
        assert db.scalar(select(User).where(User.email == "rohan.das@example.com")) is not None

    dup = admin_client.post("/admin/students", data={"name": "Rohan", "email": "rohan.das@example.com"})
    assert "already an account" in dup.text

    # The invite link lets the student set a password and sign in.
    from fastapi.testclient import TestClient

    from casebook.main import app
    from tests.conftest import _csrf

    with TestClient(app) as anon:
        page = anon.get(f"/invite/{token}")
        assert page.status_code == 200 and "Welcome, Rohan" in page.text
        r = anon.post(f"/invite/{token}", data={"password": "longenough1", "confirm": "longenough1",
                                                "csrf_token": _csrf(page.text)}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/student"
        # Used once: the link stops working.
        assert anon.get(f"/invite/{token}").status_code == 410


def test_students_csv_import(admin_client):
    csv_text = "name,email,batch\nMeera Iyer,meera.iyer@example.com,2026 batch\nNo Email,,\nNeha Again,neha.pillai@casebook.local\n"
    r = admin_client.post("/admin/students/import", files={"file": ("s.csv", csv_text.encode(), "text/csv")})
    assert r.status_code == 200
    assert "Added 1 student" in r.text and "Some rows were skipped" in r.text and "already has an account" in r.text


def test_stale_login_page_shows_form_again(seeded):
    from fastapi.testclient import TestClient

    from casebook.main import app
    from tests.conftest import _csrf

    creds = {"email": "admin@casebook.local", "password": "admin12345", "role": "admin"}
    with TestClient(app) as client:
        stale = _csrf(client.get("/login").text)
        client.cookies.clear()  # as after a restart with a new SECRET_KEY
        r = client.post("/login", data={**creds, "csrf_token": stale}, follow_redirects=False)
        assert r.status_code == 200
        assert "out of date" in r.text
        fresh = _csrf(r.text)
        assert fresh and fresh != stale
        r = client.post("/login", data={**creds, "csrf_token": fresh}, follow_redirects=False)
        assert r.status_code == 303
