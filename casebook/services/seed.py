"""Seed data. By default only the course, the admin and a few student logins:
everything else (syllabus, cases, rules, answers) comes from using the app.

`run(db, demo=True)` also loads the parsed syllabus, the 2.7 casebook, starter
rules and marked answers. Only the test suite uses that.

Safe to run more than once: existing rows are left alone.
"""

import json
import logging
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casebook.auth import hash_password
from casebook.config import settings
from casebook.models import ROLE_ADMIN, ROLE_STUDENT, Course, Subject, User, utcnow

log = logging.getLogger("casebook.seed")

SEED_DIR = Path(__file__).resolve().parent.parent.parent / "seed"

COURSE_NAME = "PG Diploma in Human Resource Management"
DEFAULT_COURSE_SETTINGS = {
    "cases_per_day": 10,
    "questions_per_case": 4,
    "marks_per_question": 5,
    "style_sample_path": None,
    "apply_rules": True,
}
DEMO_STUDENT_PASSWORD = "student123"
DEMO_STUDENTS = [
    ("Neha Pillai", "neha.pillai@casebook.local"),
    ("Arjun Mehta", "arjun.mehta@casebook.local"),
    ("Fatima Shaikh", "fatima.shaikh@casebook.local"),
    ("Rahul Verma", "rahul.verma@casebook.local"),
    ("Priya Nair", "priya.nair@casebook.local"),
]


def get_course(db: Session) -> Course:
    """The single course. Created on first use."""
    course = db.scalar(select(Course).order_by(Course.id).limit(1))
    if course is None:
        course = Course(name=COURSE_NAME, settings=dict(DEFAULT_COURSE_SETTINGS))
        db.add(course)
        db.flush()
    return course


def ensure_admin(db: Session) -> User:
    email = settings.admin_email.lower()
    admin = db.scalar(select(User).where(User.email == email))
    if admin is None:
        admin = User(
            role=ROLE_ADMIN,
            name=settings.admin_name,
            email=email,
            password_hash=hash_password(settings.admin_password),
        )
        db.add(admin)
        db.flush()
        log.info("Created admin %s", email)
    return admin


def ensure_demo_students(db: Session) -> list[User]:
    students = []
    for name, email in DEMO_STUDENTS:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                role=ROLE_STUDENT,
                name=name,
                email=email,
                batch="2026 batch",
                password_hash=hash_password(DEMO_STUDENT_PASSWORD),
            )
            db.add(user)
            db.flush()
        students.append(user)
    return students


def ensure_syllabus(db: Session, course: Course) -> None:
    """Load seed/syllabus.json (made by the parser from docs/) once."""
    has_subjects = db.scalar(select(func.count()).select_from(Subject).where(Subject.course_id == course.id))
    if has_subjects:
        return
    from casebook.services.syllabus_store import save_syllabus

    data = json.loads((SEED_DIR / "syllabus.json").read_text())
    save_syllabus(
        db,
        course,
        data,
        data.get("flags", {}),
        source_path=data.get("source"),
        filename=Path(data.get("source", "syllabus.pdf")).name,
    )
    log.info("Loaded syllabus: %d subjects", len(data["subjects"]))


def ensure_casebook(db: Session, course: Course) -> None:
    """Load the 2.7 casebook as case #1 of each day, approve 2.7 and point
    "today" at its Day 9 so the student side has something to show."""
    from casebook.models import Case
    from casebook.services.cases import new_case

    data = json.loads((SEED_DIR / "casebook_2_7.json").read_text())
    subject = db.scalar(select(Subject).where(Subject.course_id == course.id, Subject.code == data["subject"]))
    if subject is None:
        return
    days = {d.n: d for d in subject.days}
    added = 0
    for cd in data["cases"]:
        day = days.get(cd["day"])
        if day is None:
            continue
        if db.scalar(select(Case).where(Case.day_id == day.id, Case.origin == "casebook")):
            continue
        for other in day.cases:
            other.idx += 1
        case = new_case(day, cd, idx=1, origin="casebook", status="edited")
        case.shared_at = utcnow()
        db.add(case)
        added += 1
    if added:
        subject.status = "approved"
        subject.approved_at = subject.approved_at or utcnow()
        day9 = days.get(9)
        if day9 is not None:
            course.current_day_id = day9.id
        log.info("Loaded %d casebook cases into %s", added, subject.code)
    db.flush()


DEMO_RULES = [
    ("writing", "all", None, "Use Indian companies when a reliable public source exists."),
    ("writing", "all", None, "Write amounts in ₹ using lakh and crore."),
    ("writing", "day_type", "practical", "On practical days, ask for the full document (letter, checklist, calendar), "
                                         "not questions about it."),
    ("marking", "all", None, "Don't take marks off for spelling or grammar unless the meaning is unclear."),
    ("marking", "day_type", "seminar", "On seminar days, mark the proposal's reasoning, not presentation style."),
]


def ensure_rules(db: Session) -> None:
    from casebook.models import Rule
    from casebook.services.rules import bump_version

    if db.scalar(select(Rule.id).limit(1)):
        return
    for kind, scope, ref, text in DEMO_RULES:
        db.add(Rule(text=text, kind=kind, scope=scope, scope_ref=ref, source="manual", source_label="Written by you",
                    status="accepted", active=True, decided_at=utcnow()))
    db.flush()
    bump_version(db, "Starter rules")


def run(db: Session, demo: bool = False) -> None:
    course = get_course(db)
    ensure_admin(db)
    ensure_demo_students(db)
    if not demo:
        return
    ensure_syllabus(db, course)
    ensure_casebook(db, course)
    ensure_rules(db)
    from casebook.services.demo_marks import ensure_demo_submissions

    ensure_demo_submissions(db)
