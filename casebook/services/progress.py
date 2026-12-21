"""Numbers for the admin's progress charts: one student over time, and the
whole class. Averages use confirmed marks only, the same as the roster."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from casebook.models import ROLE_STUDENT, Day, Submission, User

# The order criteria appear in, so a chart never reorders them by value.
CRITERIA = ["decision", "reasoning", "completeness", "method", "result", "interpretation"]


@dataclass
class Score:
    sub: Submission
    value: float | None  # confirmed total, or the AI total while it waits for the teacher
    out_of: int
    confirmed: bool

    @property
    def day(self) -> Day:
        return self.sub.day

    @property
    def pct(self) -> float:
        return 0.0 if self.value is None or not self.out_of else max(0.0, min(100.0, self.value / self.out_of * 100))


def score_of(sub: Submission) -> Score:
    confirmed = sub.status == "confirmed"
    value = sub.final_total if confirmed else sub.ai_total
    return Score(sub=sub, value=value, out_of=sub.max_total or 20, confirmed=confirmed)


def student_scores(db: Session, student_id: int) -> list[Score]:
    subs = db.scalars(select(Submission).join(Day).where(Submission.student_id == student_id)
                      .order_by(Day.seq)).all()
    return [score_of(s) for s in subs]


def average(scores: list[Score]) -> float | None:
    done = [s.value for s in scores if s.confirmed and s.value is not None]
    return sum(done) / len(done) if done else None


def kind_of(criterion: dict[str, Any]) -> str:
    """The criterion's kind; older cases without one are matched by label."""
    kind = (criterion.get("kind") or "").lower()
    if kind in CRITERIA:
        return kind
    label = str(criterion.get("label") or "").lower()
    return next((k for k in CRITERIA if k in label), "other")


@dataclass
class CriterionShare:
    key: str
    label: str
    got: float = 0.0
    out_of: float = 0.0

    @property
    def pct(self) -> float:
        return self.got / self.out_of * 100 if self.out_of else 0.0


def criterion_shares(scores: list[Score]) -> list[CriterionShare]:
    """Share of the available marks earned per kind of criterion, over the
    student's confirmed answers. Kinds the student was never marked on are left out."""
    shares: dict[str, CriterionShare] = {}
    for s in scores:
        if not s.confirmed:
            continue
        for q in s.sub.per_question or []:
            for c in q.get("criteria", []):
                kind = kind_of(c)
                share = shares.setdefault(kind, CriterionShare(kind, kind.title()))
                share.got += float(c.get("marks") or 0)
                share.out_of += float(c.get("max") or 0)
    order = {k: i for i, k in enumerate(CRITERIA)}
    return sorted((s for s in shares.values() if s.out_of), key=lambda s: (order.get(s.key, 99), s.label))


@dataclass
class DayAverage:
    day: Day
    avg: float
    out_of: int
    count: int

    @property
    def pct(self) -> float:
        return self.avg / self.out_of * 100 if self.out_of else 0.0


def class_by_day(db: Session, limit: int = 14) -> list[DayAverage]:
    """Class average of confirmed marks for each of the latest days that have any."""
    subs = db.scalars(select(Submission).where(Submission.status == "confirmed")).all()
    by_day: dict[int, list[Score]] = {}
    for s in subs:
        by_day.setdefault(s.day_id, []).append(score_of(s))
    rows = []
    for scores in by_day.values():
        values = [s.value for s in scores if s.value is not None]
        if values:
            rows.append(DayAverage(day=scores[0].day, avg=sum(values) / len(values),
                                   out_of=scores[0].out_of, count=len(values)))
    rows.sort(key=lambda r: r.day.seq)
    return rows[-limit:]


@dataclass
class StudentRow:
    user: User
    avg: float | None
    submitted: int
    confirmed: int
    out_of: int = 20
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def pct(self) -> float:
        return self.avg / self.out_of * 100 if self.avg is not None and self.out_of else 0.0


def class_ranking(db: Session) -> list[StudentRow]:
    """Every active student with their confirmed average, best first. Students
    without confirmed marks go last, by name."""
    students = db.scalars(select(User).where(User.role == ROLE_STUDENT, User.active.is_(True))
                          .order_by(User.name)).all()
    subs = db.scalars(select(Submission)).all()
    mine: dict[int, list[Score]] = {}
    for s in subs:
        mine.setdefault(s.student_id, []).append(score_of(s))
    rows = []
    for u in students:
        scores = mine.get(u.id, [])
        rows.append(StudentRow(user=u, avg=average(scores), submitted=len(scores),
                               confirmed=sum(1 for s in scores if s.confirmed)))
    rows.sort(key=lambda r: (r.avg is None, -(r.avg or 0), r.user.name))
    return rows


def class_average(rows: list[StudentRow]) -> float | None:
    """Mean of the students' averages, so each student counts once."""
    values = [r.avg for r in rows if r.avg is not None]
    return sum(values) / len(values) if values else None
