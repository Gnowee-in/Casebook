"""Boosted navigation, preload caching and in-place redirects."""

import json

from sqlalchemy import select


def test_preloaded_page_is_briefly_cacheable(admin_client):
    r = admin_client.get("/admin/rules", headers={"HX-Request": "true", "HX-Preloaded": "true"})
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "private, max-age=5"
    assert "HX-Request" in r.headers["Vary"]
    plain = admin_client.get("/admin/rules")
    assert "max-age" not in plain.headers.get("Cache-Control", "")


def test_htmx_redirect_swaps_in_place(admin_client):
    r = admin_client.post("/admin/syllabus/upload", headers={"HX-Request": "true"},
                          data={"settings_only": "true", "cases_per_day": "10", "questions_per_case": "4",
                                "marks_per_question": "5", "apply_rules": "true"})
    assert r.status_code == 200
    assert "HX-Redirect" not in r.headers
    location = json.loads(r.headers["HX-Location"])
    assert location["path"] == "/admin/syllabus" and location["target"] == "body"


def test_sign_in_still_reloads_the_page(seeded):
    from fastapi.testclient import TestClient

    from casebook.main import app
    from tests.conftest import _csrf

    with TestClient(app) as client:
        token = _csrf(client.get("/login").text)
        r = client.post("/login", headers={"HX-Request": "true"},
                        data={"email": "admin@casebook.local", "password": "admin12345", "role": "admin",
                              "csrf_token": token})
        assert r.headers.get("HX-Redirect") == "/admin"


def test_boosted_form_errors_are_swapped(seeded):
    from fastapi.testclient import TestClient

    from casebook.main import app
    from tests.conftest import _csrf

    with TestClient(app) as client:
        token = _csrf(client.get("/login").text)
        r = client.post("/login", headers={"HX-Request": "true"},
                        data={"email": "admin@casebook.local", "password": "wrong", "role": "admin",
                              "csrf_token": token})
        assert r.status_code == 200
        assert "don't match" in r.text.replace("&#39;", "'")


def test_preloading_a_result_does_not_mark_it_read(student_client):
    from casebook.db import session_scope
    from casebook.models import Submission, User

    with session_scope() as db:
        neha = db.scalar(select(User).where(User.email == "neha.pillai@casebook.local"))
        sub = db.scalar(select(Submission).where(Submission.student_id == neha.id, Submission.status == "confirmed")
                        .order_by(Submission.id).limit(1))
        sub.seen_at = None
        sub_id = sub.id

    r = student_client.get(f"/student/results/{sub_id}", headers={"HX-Request": "true", "HX-Preloaded": "true"})
    assert r.status_code == 200
    with session_scope() as db:
        assert db.get(Submission, sub_id).seen_at is None

    student_client.get(f"/student/results/{sub_id}")
    with session_scope() as db:
        assert db.get(Submission, sub_id).seen_at is not None
