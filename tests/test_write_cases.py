"""Writing cases for a chosen subject, day range and number per day."""

import pytest
from sqlalchemy import func, select

from tests.test_casegen import fake_case


def _days(code="2.7"):
    from casebook.db import session_scope
    from casebook.models import Subject

    with session_scope() as db:
        s = db.scalar(select(Subject).where(Subject.code == code))
        return {d.n: (d.id, len(d.cases)) for d in s.days if not d.is_gap}


def test_dialog_counts_new_cases(admin_client):
    days = _days()
    r = admin_client.get("/admin/write?subject=2.7&day_from=3&day_to=5&per_day=100")
    assert r.status_code == 200
    expected = sum(100 - days[n][1] for n in (3, 4, 5))
    assert f"{expected:,} new cases" in r.text and "for 3 days" in r.text
    assert 'name="day_from"' in r.text and 'name="per_day"' in r.text and 'max="100"' in r.text

    one = admin_client.get("/admin/write?subject=2.7&day=10")
    assert '<option value="10" selected>' in one.text


def test_generate_sends_range_and_count(admin_client, monkeypatch):
    from casebook.config import Settings
    from casebook.routers.admin import subjects

    sent = {}

    class FakeJob:
        progress: dict = {}

    def fake_enqueue(db, kind, payload, **kw):
        sent.update(kind=kind, payload=payload)
        return FakeJob()

    monkeypatch.setattr(Settings, "ai_enabled", property(lambda self: True))
    monkeypatch.setattr(subjects, "enqueue", fake_enqueue)
    days = _days()
    r = admin_client.post("/admin/subjects/2.7/generate",
                          data={"mode": "fill", "day_from": "6", "day_to": "4", "per_day": "25"})
    assert r.status_code in (200, 303)
    assert sent["kind"] == "generate" and sent["payload"]["per_day"] == 25
    assert sorted(sent["payload"]["day_ids"]) == sorted(days[n][0] for n in (4, 5, 6))

    bad = admin_client.post("/admin/subjects/2.7/generate", data={"day_from": "4", "day_to": "4", "per_day": "101"},
                            headers={"HX-Request": "true"})
    assert "between 1 and 100" in bad.headers.get("HX-Trigger", "")


@pytest.mark.asyncio
async def test_per_day_overrides_the_course_setting(seeded, monkeypatch):
    from casebook.ai.checkpoint import run_graph
    from casebook.ai.graphs import casegen
    from casebook.db import session_scope
    from casebook.models import Case, Job

    counter = {"n": 1000}

    async def fake_structured(schema, system, user, *, check=None, **kw):
        want = int(user.rsplit("Write ", 1)[1].split(" ")[0])
        cases = []
        for _ in range(want):
            counter["n"] += 1
            cases.append(fake_case(counter["n"]))
        return casegen.CaseBatch(cases=cases)

    monkeypatch.setattr(casegen, "structured", fake_structured)
    day_id, have = _days()[12]
    with session_scope() as db:
        job = Job(kind="generate", payload={}, progress={})
        db.add(job)
        db.flush()
        job_id = job.id
        subject_id = db.get(casegen.Day, day_id).subject_id
    await run_graph(casegen.build(), {"job_id": job_id, "subject_id": subject_id, "mode": "fill",
                                      "only_day_ids": [day_id], "per_day": have + 5, "own_progress": True},
                    f"test-per-day-{job_id}")
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(Case).where(Case.day_id == day_id)) == have + 5
