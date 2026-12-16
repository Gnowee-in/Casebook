import json

from sqlalchemy import select

from tests.conftest import ROOT


def test_reupload_keeps_admin_filled_gap(seeded):
    from casebook.db import session_scope
    from casebook.models import Course, Subject
    from casebook.services.syllabus_store import save_syllabus

    data = json.loads((ROOT / "seed" / "syllabus.json").read_text())
    with session_scope() as db:
        s = db.scalar(select(Subject).where(Subject.code == "2.5"))
        day16 = next(d for d in s.days if d.n == 16)
        assert day16.is_gap
        day16.topic, day16.day_type, day16.is_gap = "Adult learning at work", "topic", False

    with session_scope() as db:
        course = db.scalar(select(Course))
        save_syllabus(db, course, data, data["flags"])

    with session_scope() as db:
        s = db.scalar(select(Subject).where(Subject.code == "2.5"))
        day16 = next(d for d in s.days if d.n == 16)
        assert day16.topic == "Adult learning at work" and not day16.is_gap
        assert not any(f["kind"] == "missing_day" for f in s.flags)
        assert len(s.days) == 20
