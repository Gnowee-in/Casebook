"""Database models.

JSON columns are replaced as a whole when they change (assign a new dict or
list), because SQLAlchemy does not track in-place edits of plain JSON values.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


# Status and kind values, kept as plain strings in the database.
ROLE_ADMIN, ROLE_STUDENT = "admin", "student"

SUBJECT_STATUSES = ("ready", "in_review", "approved", "live")
CASE_STATUSES = ("ai_draft", "edited")
QUESTION_TYPES = ("open", "calculation")
RULE_KINDS = ("writing", "marking")
RULE_SCOPES = ("all", "subject", "day_type")
RULE_SOURCES = ("hand_edit", "ai_chat", "mark_change", "manual")
RULE_STATUSES = ("pending", "accepted", "discarded")
SUBMISSION_STATUSES = ("submitted", "ai_marked", "flagged", "confirmed")
JOB_STATUSES = ("queued", "running", "done", "failed")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    batch: Mapped[str | None] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    invited_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]

    submissions: Mapped[list["Submission"]] = relationship(back_populates="student")

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def initials(self) -> str:
        parts = [p for p in self.name.split() if p]
        return "".join(p[0] for p in parts[:2]).upper() or "?"


class Course(Base):
    """The one course this install runs. Holds the "today" pointer."""

    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    syllabus_path: Mapped[str | None] = mapped_column(String(500))
    syllabus_filename: Mapped[str | None] = mapped_column(String(300))
    uploaded_at: Mapped[datetime | None]
    # cases_per_day, questions_per_case, marks_per_question, style_sample_path, apply_rules
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Plain column (no FK) to avoid a courses/subjects/days cycle in create_all.
    current_day_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    subjects: Mapped[list["Subject"]] = relationship(
        back_populates="course", order_by="Subject.order", cascade="all, delete-orphan"
    )
    current_day: Mapped["Day | None"] = relationship(
        primaryjoin="foreign(Course.current_day_id) == Day.id", viewonly=True
    )


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    order: Mapped[int]
    duration_hours: Mapped[int | None]
    ceus: Mapped[float | None]
    description: Mapped[str] = mapped_column(Text, default="")
    learning_outcome: Mapped[str] = mapped_column(Text, default="")
    # [{"component": "Assignments", "marks": 20, "note": "2 assignments"}]
    assessment: Mapped[list[Any]] = mapped_column(default=list)
    # [{"kind": "missing_day", "message": "...", "day_n": 16}]
    flags: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(16), default="ready")
    approved_at: Mapped[datetime | None]
    generated_at: Mapped[datetime | None]

    course: Mapped[Course] = relationship(back_populates="subjects")
    days: Mapped[list["Day"]] = relationship(
        back_populates="subject", order_by="Day.n", cascade="all, delete-orphan"
    )

    @property
    def is_visible_to_students(self) -> bool:
        return self.status in ("approved", "live")

    @property
    def label(self) -> str:
        return f"{self.code} {self.title}"


class Day(Base):
    __tablename__ = "days"
    __table_args__ = (UniqueConstraint("subject_id", "n"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"), index=True)
    n: Mapped[int]
    # Position in the whole course (1..240), used for "Day X of 240".
    seq: Mapped[int] = mapped_column(index=True)
    topic: Mapped[str | None] = mapped_column(Text)
    day_type: Mapped[str] = mapped_column(String(32), default="topic")
    is_gap: Mapped[bool] = mapped_column(default=False)

    subject: Mapped[Subject] = relationship(back_populates="days")
    cases: Mapped[list["Case"]] = relationship(
        back_populates="day", order_by="Case.idx", cascade="all, delete-orphan"
    )

    @property
    def label(self) -> str:
        return f"Day {self.n}"


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    day_id: Mapped[int] = mapped_column(ForeignKey("days.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(default=1)
    company: Mapped[str] = mapped_column(String(200))
    industry: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(300))
    hook: Mapped[str] = mapped_column(Text, default="")
    background: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(Text, default="")
    situation: Mapped[str] = mapped_column(Text, default="")
    # "Your task" line shown to students under the questions.
    task: Mapped[str] = mapped_column(Text, default="")
    # Free text shown to the admin as "How the AI marks this case".
    marking_note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="ai_draft")
    difficulty: Mapped[str] = mapped_column(String(16), default="standard")
    origin: Mapped[str] = mapped_column(String(16), default="ai")  # ai | casebook
    rule_set_version: Mapped[int] = mapped_column(default=0)
    # Students only see a case once the admin shares it. New AI cases start unshared.
    shared_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    day: Mapped[Day] = relationship(back_populates="cases")
    questions: Mapped[list["Question"]] = relationship(
        back_populates="case", order_by="Question.n", cascade="all, delete-orphan"
    )
    revisions: Mapped[list["CaseRevision"]] = relationship(
        back_populates="case", order_by="CaseRevision.id", cascade="all, delete-orphan"
    )
    messages: Mapped[list["CaseMessage"]] = relationship(
        back_populates="case", order_by="CaseMessage.id", cascade="all, delete-orphan"
    )

    @property
    def total_marks(self) -> int:
        return sum(q.marks for q in self.questions)

    @property
    def question_mix(self) -> str:
        calc = sum(1 for q in self.questions if q.qtype == "calculation")
        opened = len(self.questions) - calc
        parts = []
        if opened:
            parts.append(f"{opened} open")
        if calc:
            parts.append(f"{calc} calculation")
        return " · ".join(parts)


class Question(Base):
    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    n: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    qtype: Mapped[str] = mapped_column(String(16), default="open")
    marks: Mapped[int] = mapped_column(default=5)
    # [{"label": "Decision", "marks": 2}, ...]
    criteria: Mapped[list[Any]] = mapped_column(default=list)
    suggested_answer: Mapped[str] = mapped_column(Text, default="")
    # {"values": [{"label": "Bonus", "value": 8900, "tolerance": 0.5, "unit": "Rs"}]}
    expected: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    case: Mapped[Case] = relationship(back_populates="questions")


class CaseRevision(Base):
    """A before/after snapshot of a case, for diffs and rule suggestions."""

    __tablename__ = "case_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(16))  # hand | chat | regenerate
    field: Mapped[str | None] = mapped_column(String(100))
    before: Mapped[dict[str, Any]] = mapped_column(default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    case: Mapped[Case] = relationship(back_populates="revisions")


class CaseMessage(Base):
    """One message in the admin's "Ask AI" chat about a case."""

    __tablename__ = "case_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("rules.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    case: Mapped[Case] = relationship(back_populates="messages")


class Rule(Base):
    __tablename__ = "rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(16), default="all")
    # Subject code for scope=subject, day type for scope=day_type.
    scope_ref: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16), default="manual")
    source_label: Mapped[str] = mapped_column(String(300), default="")
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id", ondelete="SET NULL"))
    submission_id: Mapped[int | None] = mapped_column(ForeignKey("submissions.id", ondelete="SET NULL"))
    # {"before": "...", "after": "..."} shown in the save-as-rule dialog
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_at: Mapped[datetime | None]

    @property
    def is_live(self) -> bool:
        return self.status == "accepted" and self.active


class RuleSetVersion(Base):
    """Snapshot of the live rules. Cases store the version they were written with."""

    __tablename__ = "rule_set_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_ids: Mapped[list[Any]] = mapped_column(default=list)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("student_id", "case_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day_id: Mapped[int] = mapped_column(ForeignKey("days.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    pdf_path: Mapped[str] = mapped_column(String(500))
    pdf_name: Mapped[str] = mapped_column(String(300), default="answer.pdf")
    pages: Mapped[int] = mapped_column(default=0)
    size_bytes: Mapped[int] = mapped_column(default=0)
    missing_headings: Mapped[list[Any]] = mapped_column(default=list)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    # One entry per question, see casebook/ai/graphs/marking.py for the shape.
    per_question: Mapped[list[Any]] = mapped_column(default=list)
    ai_total: Mapped[float | None]
    teacher_total: Mapped[float | None]
    # {"overall": "high" | "low", "low_questions": [3]}
    confidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    flagged: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(16), default="submitted", index=True)
    ai_feedback: Mapped[str] = mapped_column(Text, default="")
    feedback: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime] = mapped_column(default=utcnow)
    marked_at: Mapped[datetime | None]
    confirmed_at: Mapped[datetime | None]
    seen_at: Mapped[datetime | None]

    student: Mapped[User] = relationship(back_populates="submissions")
    day: Mapped[Day] = relationship()
    case: Mapped[Case] = relationship()

    @property
    def final_total(self) -> float | None:
        if self.status != "confirmed":
            return None
        return self.teacher_total if self.teacher_total is not None else self.ai_total

    @property
    def max_total(self) -> int:
        return sum(q.marks for q in self.case.questions) if self.case else 20


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # {"step": "cases", "steps": [...], "done": 3, "total": 20, "warnings": [...], "message": "..."}
    progress: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    @property
    def is_active(self) -> bool:
        return self.status in ("queued", "running")


class Activity(Base):
    __tablename__ = "activity"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32), default="info")
    link: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
