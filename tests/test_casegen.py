"""Case generation graph with a fake model: checks fan-out, top-up and the
checkpointed runner without calling OpenAI."""

import pytest
from sqlalchemy import func, select

from casebook.ai.schemas import CaseBatch, CaseDraft, Criterion, ExpectedValue, QuestionDraft


def fake_case(i: int) -> CaseDraft:
    qs = [
        QuestionDraft(
            text=f"Question {n}", type="calculation" if n == 2 else "open", marks=5,
            criteria=[Criterion(label="Method", marks=2, kind="method"), Criterion(label="Result", marks=2, kind="result"),
                      Criterion(label="Interpretation", marks=1, kind="interpretation")] if n == 2 else
                     [Criterion(label="Decision", marks=2, kind="decision"), Criterion(label="Reasoning", marks=2, kind="reasoning"),
                      Criterion(label="Completeness", marks=1, kind="completeness")],
            suggested_answer="An answer",
            expected=[ExpectedValue(label="Bonus", value=8900, tolerance=0.5, unit="Rs")] if n == 2 else [],
        )
        for n in range(1, 5)
    ]
    return CaseDraft(company=f"Company {i}", industry="Retail", title=f"Case {i}", hook="Hook", background="Facts.",
                     source="Report 2025", situation="Imagine a team.", task="Answer.", marking_note="Note.", questions=qs)


@pytest.mark.asyncio
async def test_casegen_tops_up_each_day(seeded, monkeypatch):
    from casebook.ai.checkpoint import run_graph
    from casebook.ai.graphs import casegen
    from casebook.db import session_scope
    from casebook.models import Case, Course, Day, Job, Subject

    counter = {"n": 0, "calls": 0}

    async def fake_structured(schema, system, user, *, check=None, **kw):
        counter["calls"] += 1
        want = int(user.rsplit("Write ", 1)[1].split(" ")[0])
        cases = []
        for _ in range(want):
            counter["n"] += 1
            cases.append(fake_case(counter["n"]))
        result = CaseBatch(cases=cases)
        assert check is None or check(result) == []
        return result

    monkeypatch.setattr(casegen, "structured", fake_structured)
    with session_scope() as db:
        course = db.scalar(select(Course))
        course.settings = {**(course.settings or {}), "cases_per_day": 4}
        subject = db.scalar(select(Subject).where(Subject.code == "2.7"))
        day_ids = [d.id for d in subject.days if d.n in (1, 2)]
        job = Job(kind="generate", payload={}, progress={})
        db.add(job)
        db.flush()
        job_id, subject_id = job.id, subject.id

    await run_graph(casegen.build(), {"job_id": job_id, "subject_id": subject_id, "mode": "fill",
                                      "only_day_ids": day_ids, "own_progress": True}, f"test-{job_id}")
    with session_scope() as db:
        for day_id in day_ids:
            count = db.scalar(select(func.count()).select_from(Case).where(Case.day_id == day_id))
            assert count == 4  # 1 casebook case + 3 written
        job = db.get(Job, job_id)
        assert job.progress["total"] == 6 and job.progress["done"] == 6
        written = db.scalar(select(Case).where(Case.day_id == day_ids[0], Case.origin == "ai"))
        q2 = written.questions[1]
        assert q2.qtype == "calculation" and q2.expected["values"][0]["value"] == 8900
        assert db.get(Subject, subject_id).generated_at is not None
        day = db.get(Day, day_ids[0])
        assert [c.idx for c in sorted(day.cases, key=lambda c: c.idx)] == [1, 2, 3, 4]
    assert counter["calls"] == 2  # one batch of 3 per day

    # Running again tops nothing up.
    await run_graph(casegen.build(), {"job_id": job_id, "subject_id": subject_id, "mode": "fill",
                                      "only_day_ids": day_ids, "own_progress": True}, f"test-{job_id}-again")
    assert counter["calls"] == 2


def test_batch_check_catches_bad_marks():
    from casebook.ai.graphs.casegen import _check_batch

    bad = fake_case(1)
    bad.questions[0].criteria[0].marks = 3
    problems = _check_batch(CaseBatch(cases=[bad]), 1, 4, 5, ["Company 1 (Retail): x"])
    assert any("add up to 6" in p for p in problems)
    assert any("reuses the company" in p for p in problems)


def test_industry_hints_differ_within_and_across_days():
    from casebook.ai.graphs.casegen import industry_hints

    day1 = industry_hints(1, 1, 3)
    assert len(set(day1)) == 3
    firsts = {industry_hints(n, 1, 1)[0] for n in range(1, 8)}
    assert len(firsts) == 7


def test_gap_days_collapse_into_ranges():
    from casebook.ai.graphs.syllabus import day_spans

    assert day_spans([3, 4, 5, 9]) == ["Days 3 to 5", "Day 9"]
    assert day_spans(list(range(1, 26))) == ["Days 1 to 25"]
    assert day_spans([]) == []


def test_ai_text_loses_em_and_en_dashes():
    from casebook.ai.llm import no_dashes

    assert no_dashes("commendable\u2014this is good") == "commendable, this is good"
    assert no_dashes("a gap \u2013 here") == "a gap, here"
    assert no_dashes("pay 5\u201310% more") == "pay 5 to 10% more"
    assert no_dashes("on-device pay") == "on-device pay"
