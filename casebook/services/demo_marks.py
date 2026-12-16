"""Demo answers and marks for the seeded students, so the marking queue,
results and overview have something to show without an OpenAI key.

Answers are built from each case's suggested answer, trimmed to fit each
student's level, then marked with the same structure the AI produces.
Calculation results are checked in code, exactly as in real marking.
"""

import random
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.config import settings
from casebook.models import Activity, Case, Day, Submission, Subject, User, utcnow

# Ability per student: chance of meeting each criterion.
ABILITY = {"neha.pillai": 0.86, "arjun.mehta": 0.74, "fatima.shaikh": 0.9, "rahul.verma": 0.62, "priya.nair": 0.7}
# Day 9 (today) answers waiting for the teacher: student -> low-confidence question or None.
TODAY = {"arjun.mehta": 3, "fatima.shaikh": None, "rahul.verma": None, "priya.nair": 2}
# Days some students skipped.
SKIPPED = {("rahul.verma", 4), ("priya.nair", 6), ("arjun.mehta", 2)}

ASCII = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "×": "x",
                       "₹": "Rs ", "•": "-", " ": " "})


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def _answer(case_q, frac: float) -> str:
    parts = _sentences(case_q.suggested_answer or "")
    if not parts:
        return ""
    keep = max(1, round(len(parts) * frac))
    return " ".join(parts[:keep])


def _mark_criteria(q: dict[str, Any], rng: random.Random, ability: float, unsure: bool) -> None:
    words = q["answer"].split()
    quote = " ".join(words[: min(14, len(words))]).rstrip(".,;") if words else ""
    unsure_done = False
    for c in q["criteria"]:
        if c["source"] == "code":
            continue
        r = rng.random()
        if r < ability:
            got, status = float(c["max"]), "met"
        elif r < ability + (1 - ability) * 0.55:
            got, status = (round(c["max"] / 2 * 2) / 2 if c["max"] > 1 else 0.5), "partly"
        else:
            got, status = 0.0, "not_met"
        if status == "met":
            reason = "Covered clearly, with details from the case."
        elif status == "partly":
            reason = f"{c['label']} is mentioned but not explained with the case."
        else:
            reason = f"The answer doesn't cover {c['label'].lower()}."
        conf = round(rng.uniform(0.8, 0.96), 2)
        if unsure and not unsure_done and status != "met":
            conf = 0.45
            reason = (f"The answer hints at {c['label'].lower()} but never says it directly, so this mark "
                      "could go either way.")
            unsure_done = True
        c.update(ai=got, marks=got, status=status, evidence=quote if status != "not_met" else "",
                 reason=reason, confidence=conf)
    if unsure and not unsure_done:
        # Make sure the flagged question really is low confidence.
        c = next(c for c in q["criteria"] if c["source"] != "code")
        c["confidence"] = 0.45
        c["reason"] = "AI wasn't sure this point is made clearly enough for full marks."
    missed = [c["label"].lower() for c in q["criteria"] if (c["marks"] or 0) < c["max"]]
    missed = [c["label"] for c in q["criteria"] if (c["marks"] or 0) < c["max"]]
    q["feedback"] = "Clear and complete." if not missed else f"Lost marks on: {', '.join(missed)}."
    confs = [c["confidence"] for c in q["criteria"] if c["confidence"] is not None]
    q["confidence"] = min(confs) if confs else 1.0


def _feedback(questions: list[dict[str, Any]]) -> str:
    full = [f"Q{q['n']}" for q in questions if all((c["marks"] or 0) >= c["max"] for c in q["criteria"])]
    weakest = min(questions, key=lambda q: sum(c["marks"] or 0 for c in q["criteria"]) - q["max"])
    lost = [c["label"].lower() for c in weakest["criteria"] if (c["marks"] or 0) < c["max"]]
    parts = []
    if full:
        joined = full[0] if len(full) == 1 else ", ".join(full[:-1]) + " and " + full[-1]
        parts.append(f"Good work on {joined}: your points are clear and use the case.")
    else:
        parts.append("You understood the case and answered every question.")
    if lost:
        named = " and ".join(f"“{c['label']}”" for c in weakest["criteria"] if (c["marks"] or 0) < c["max"])
        parts.append(f"In Q{weakest['n']} you lost marks on {named}. Back each point with a detail from the case.")
    if any(q["type"] == "calculation" for q in questions):
        parts.append("Keep showing your working for calculations so method marks are easy to give.")
    return " ".join(parts)


def _write_pdf(path: Path, title: str, questions: list[dict[str, Any]]) -> int:
    try:
        from fpdf import FPDF
    except ImportError:
        return 0
    pdf = FPDF()
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.multi_cell(0, 7, title.translate(ASCII).encode("latin-1", "replace").decode("latin-1"))
    pdf.ln(3)
    for q in questions:
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, f"Q{q['n']}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 11)
        body = (q["answer"] or " ").translate(ASCII).encode("latin-1", "replace").decode("latin-1")
        pdf.multi_cell(0, 6, body)
        pdf.ln(3)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return pdf.page_no()


def _make(db: Session, student: User, case: Case, ability: float, rng: random.Random, *, status: str,
          submitted_at, unsure_q: int | None = None, teacher_bump: bool = False, seen: bool = True) -> Submission:
    from casebook.ai.graphs.marking import skeleton

    questions_model = sorted(case.questions, key=lambda q: q.n)
    frac = 0.55 + ability * 0.45 + rng.uniform(-0.1, 0.1)
    text = "\n".join(f"Q{q.n}\n{_answer(q, min(1.0, frac))}" for q in questions_model)
    sub = Submission(student_id=student.id, day_id=case.day_id, case_id=case.id, pdf_path="",
                     pdf_name=f"{student.email.split('@')[0].split('.')[0]}_day{case.day.n}.pdf",
                     extracted_text=text, status="submitted", submitted_at=submitted_at)
    db.add(sub)
    db.flush()
    sub.case = case
    questions = skeleton(sub)
    for q in questions:
        _mark_criteria(q, rng, ability, unsure=(q["n"] == unsure_q))
    ai_total = sum(c["marks"] or 0 for q in questions for c in q["criteria"])
    if teacher_bump:
        for q in questions:
            c = next((c for c in q["criteria"] if c["source"] != "code" and (c["marks"] or 0) < c["max"]), None)
            if c:
                c["marks"] = min(float(c["max"]), (c["marks"] or 0) + 1)
                break
    sub.per_question = questions
    sub.ai_total = ai_total
    sub.confidence = {f"Q{q['n']}": q["confidence"] for q in questions}
    sub.ai_feedback = _feedback(questions)
    sub.feedback = sub.ai_feedback
    sub.marked_at = submitted_at + timedelta(minutes=2)
    low = any(q["confidence"] < settings.low_confidence for q in questions)
    if status == "confirmed":
        sub.status = "confirmed"
        sub.teacher_total = sum(c["marks"] or 0 for q in questions for c in q["criteria"])
        sub.confirmed_at = submitted_at + timedelta(hours=20)
        sub.seen_at = sub.confirmed_at + timedelta(hours=3) if seen else None
    else:
        sub.flagged = low
        sub.status = "flagged" if low else "ai_marked"
    path = settings.upload_dir / "answers" / f"{sub.id}.pdf"
    pages = _write_pdf(path, f"{student.name} · Day {case.day.n} · {case.company}: {case.title}", questions)
    if pages:
        sub.pdf_path = str(path)
        sub.pages = pages
        sub.size_bytes = path.stat().st_size
    return sub


def ensure_demo_submissions(db: Session, subject_code: str = "2.7", today_n: int = 9) -> int:
    if db.scalar(select(func.count()).select_from(Submission)):
        return 0
    subject = db.scalar(select(Subject).where(Subject.code == subject_code))
    if subject is None:
        return 0
    db.flush()
    # Query cases directly: day.cases may have been loaded before the casebook was added.
    first_case: dict[int, Case] = {}
    for case in db.scalars(select(Case).join(Day).where(Day.subject_id == subject.id).order_by(Day.n, Case.idx)):
        first_case.setdefault(case.day.n, case)
    students = db.scalars(select(User).where(User.role == "student").order_by(User.id)).all()
    now = utcnow().replace(second=0, microsecond=0)
    rng = random.Random(27)
    made = 0
    for student in students:
        key = student.email.split("@")[0]
        ability = ABILITY.get(key, 0.75)
        for n in range(1, today_n):
            if n not in first_case or (key, n) in SKIPPED:
                continue
            case = first_case[n]
            when = now - timedelta(days=today_n - n, hours=rng.randint(1, 6), minutes=rng.randint(0, 59))
            pending = key == "priya.nair" and n == today_n - 1
            _make(db, student, case, ability, rng, status="ai_marked" if pending else "confirmed", submitted_at=when,
                  teacher_bump=(n == 5), seen=not (key == "neha.pillai" and n == today_n - 1))
            made += 1
        if key in TODAY and today_n in first_case:
            case = first_case[today_n]
            when = now - timedelta(hours=rng.randint(1, 4), minutes=rng.randint(0, 59))
            _make(db, student, case, ability, rng, status="ai_marked", submitted_at=when, unsure_q=TODAY[key])
            made += 1
    for minutes, actor, text, kind, link in [
        (35, "Priya Nair", f"Priya Nair submitted {subject_code} Day {today_n}", "submission", "/admin/marking"),
        (80, "Arjun Mehta", f"Arjun Mehta submitted {subject_code} Day {today_n}", "submission", "/admin/marking"),
        (60 * 18, "You", f"Confirmed marks for {subject_code} Day {today_n - 1}", "marking",
         "/admin/marking?tab=confirmed"),
    ]:
        db.add(Activity(actor=actor, text=text, kind=kind, link=link, created_at=now - timedelta(minutes=minutes)))
    db.flush()
    return made

