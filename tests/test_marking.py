"""Marking graph with a fake model, the marking queue and the confirm screen."""

import pytest
from sqlalchemy import select

from casebook.ai.schemas import CriterionMark, FeedbackDraft, QuestionMarking

GOOD = ("Q1\nA fixed salary is paid every month whatever happens. This plan pays more only for results.\n"
        "Q2\nProduction 90% x 50 = 45, quality 80% x 30 = 24, teamwork 100% x 20 = 20. Total 89 points. "
        "Bonus = 89% of Rs 10,000 = Rs 8,900.\n"
        "Q3\nMachine breakdowns cut output even when the supervisor works hard.\n"
        "Q4\nGive every supervisor a one-page sheet with the weights and a worked example.")


def _day9(db):
    from casebook.models import Case, Day, Subject
    return db.scalar(select(Case).join(Day).join(Subject).where(Subject.code == "2.7", Day.n == 9))


def _new_submission(db, email="fatima.shaikh@casebook.local", text=GOOD):
    from casebook.models import Submission, User

    student = db.scalar(select(User).where(User.email == email))
    case = _day9(db)
    old = db.scalar(select(Submission).where(Submission.student_id == student.id, Submission.day_id == case.day_id))
    if old:
        db.delete(old)
        db.flush()
    sub = Submission(student_id=student.id, day_id=case.day_id, case_id=case.id, pdf_path="", extracted_text=text)
    db.add(sub)
    db.flush()
    return sub.id


def test_seed_has_demo_answers(seeded):
    from casebook.db import session_scope
    from casebook.models import Submission

    with session_scope() as db:
        subs = db.scalars(select(Submission)).all()
        statuses = {s.status for s in subs}
        assert {"confirmed", "ai_marked", "flagged"} <= statuses
        flagged = [s for s in subs if s.status == "flagged"]
        assert flagged and all(s.flagged for s in flagged)
        # Code-checked result marks are present on calculation questions.
        day9 = [s for s in subs if s.day.n == 9]
        q2 = day9[0].per_question[1]
        assert q2["type"] == "calculation" and q2["calc_summary"].startswith("Checked in code")


@pytest.mark.asyncio
async def test_marking_graph_uses_code_for_results(seeded, monkeypatch):
    from casebook.ai.graphs import marking
    from casebook.db import session_scope
    from casebook.models import Submission

    with session_scope() as db:
        sub_id = _new_submission(db)

    seen_labels = []

    async def fake_structured(schema, system, user, *, check=None, **kw):
        if schema is FeedbackDraft:
            return FeedbackDraft(feedback="Good work. Add an example in Q1.")
        labels = [line[2:].split(" (max")[0] for line in user.split("Criteria to mark:\n")[1].split("\n\n")[0].splitlines()]
        seen_labels.append(labels)
        crit = []
        for lab in labels:
            low = lab == "Adjustment"
            crit.append(CriterionMark(label=lab, marks=0 if low else 2, max_marks=2, status="not_met" if low else "met",
                                      evidence="Machine breakdowns cut output" if not low else "", reason="ok",
                                      confidence=0.4 if low else 0.9))
        result = QuestionMarking(criteria=crit, feedback="Fine.")
        assert check is None or check(result) == []
        return result

    monkeypatch.setattr(marking, "structured", fake_structured)
    await marking.build().compile().ainvoke({"submission_id": sub_id})

    # The AI never sees the code-checked result criterion.
    assert all("Score and bonus" not in labels for labels in seen_labels)
    with session_scope() as db:
        sub = db.get(Submission, sub_id)
        assert sub.status == "flagged" and sub.flagged
        q2 = sub.per_question[1]
        result = next(c for c in q2["criteria"] if c["label"] == "Score and bonus")
        assert result["source"] == "code" and result["marks"] == 2
        assert q2["calc_summary"] == "Checked in code: expected 89 points and ₹8,900, both found."
        assert sub.ai_feedback.startswith("Good work")
        # Marks are clamped to each criterion's maximum.
        q1 = sub.per_question[0]
        assert all(c["marks"] <= c["max"] for c in q1["criteria"])


def test_marking_queue_and_tabs(admin_client):
    r = admin_client.get("/admin/marking")
    assert r.status_code == 200 and "To confirm" in r.text and "Review" in r.text
    assert "Low on Q" in r.text
    r = admin_client.get("/admin/marking?tab=confirmed&subject=2.7")
    assert r.status_code == 200 and "Confirmed" in r.text
    r = admin_client.get("/admin/marking?tab=flagged&subject=2.7&day=9")
    assert r.status_code == 200


def test_confirm_marks_with_a_change(admin_client):
    from casebook.db import session_scope
    from casebook.models import Submission

    with session_scope() as db:
        sub = db.scalars(select(Submission).where(Submission.status == "flagged")).first()
        sub_id, questions = sub.id, sub.per_question
    page = admin_client.get(f"/admin/submissions/{sub_id}")
    assert page.status_code == 200 and "Feedback to student" in page.text and "Marking rules used" in page.text

    form = {"feedback": "Well done. Add an adjustment in Q3."}
    for q in questions:
        for i, c in enumerate(q["criteria"]):
            form[f"m_{q['n']}_{i}"] = str(c["max"])  # full marks everywhere
    r = admin_client.post(f"/admin/submissions/{sub_id}/confirm", data=form, follow_redirects=False)
    assert r.status_code in (200, 303)
    with session_scope() as db:
        sub = db.get(Submission, sub_id)
        assert sub.status == "confirmed" and sub.teacher_total == 20 and sub.seen_at is None
        assert sub.feedback.startswith("Well done")


def test_confirm_rejects_bad_marks(admin_client):
    from casebook.db import session_scope
    from casebook.models import Submission

    with session_scope() as db:
        sub = db.scalars(select(Submission).where(Submission.status == "ai_marked")).first()
        sub_id = sub.id
    r = admin_client.post(f"/admin/submissions/{sub_id}/confirm", data={"m_1_0": "9", "feedback": "x"})
    assert "must be between 0 and 2" in r.text and "Give a mark for" in r.text
    with session_scope() as db:
        assert db.get(Submission, sub_id).status == "ai_marked"


def test_confirm_high_confidence(admin_client):
    from casebook.db import session_scope
    from casebook.models import Submission

    dialog = admin_client.get("/admin/marking/confirm-high?subject=2.7")
    assert dialog.status_code == 200 and "high-confidence" in dialog.text
    r = admin_client.post("/admin/marking/confirm-high", data={"subject": "2.7", "day": ""}, follow_redirects=False)
    assert r.status_code in (200, 303)
    with session_scope() as db:
        assert not db.scalars(select(Submission).where(Submission.status == "ai_marked")).all()
        assert db.scalars(select(Submission).where(Submission.status == "flagged")).all() is not None


def test_quote_found_accepts_joined_and_symbol_slips():
    from casebook.ai.graphs.marking import quote_found

    answer = ("Maximum bonus = ₹2,000 per month.\nBonus = 85% x 2,000 = 0.85 x 2,000 = ₹1,700.\n"
              "Positive effect: pay gives workers a clear link between effort and reward. A worker has a strong "
              "reason to meet the target, which raises motivation.")
    assert quote_found("Positive effect: pay gives workers a clear link... has a strong reason to meet the target", answer)
    assert quote_found("Bonus = 85% x 2,000 = 0.85 x 2,000 = \t700.", answer)  # ₹1 lost by the model
    assert quote_found("Maximum bonus = ₹2,000 per month. Positive effect: pay gives workers a clear link between effort and reward.", answer)
    assert not quote_found("Maximum bonus = ₹2,000 per month. Workers should be given stock options and longer holidays.", answer)
    assert not quote_found("Workers should be given stock options and longer holidays every year.", answer)


def test_submission_page_shimmers_and_refreshes_while_marking(admin_client):
    from casebook.db import session_scope
    from casebook.models import Job, Submission

    with session_scope() as db:
        sub = db.scalar(select(Submission).where(Submission.status != "confirmed"))
        sub_id = sub.id
        db.add(Job(kind="mark", status="running", payload={"submission_id": sub_id}))
    r = admin_client.get(f"/admin/submissions/{sub_id}")
    assert "data-job-refresh" in r.text
    assert 'id="marks-form"' in r.text and "is-loading" in r.text and 'aria-busy="true"' in r.text
    assert "Ask AI to mark again" not in r.text


def test_has_gaps():
    from casebook.ai.graphs.marking import has_gaps

    assert not has_gaps("none") and not has_gaps("None.") and not has_gaps("")
    assert not has_gaps("None: all three techniques are given.") and not has_gaps("Nothing; it is complete.")
    assert has_gaps("Does not tie the second example to Dr. Reddy's.")
