"""Demo data: the admin, a few students, the syllabus and the 2.7 casebook.

Safe to run more than once: existing rows are left alone.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.auth import hash_password
from casebook.config import settings
from casebook.models import ROLE_ADMIN, ROLE_STUDENT, Course, User

log = logging.getLogger("casebook.seed")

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


def run(db: Session) -> None:
    get_course(db)
    ensure_admin(db)
    ensure_demo_students(db)
