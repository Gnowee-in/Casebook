"""SQLite engine and session helpers."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from casebook.config import settings

settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.upload_dir.mkdir(parents=True, exist_ok=True)

engine = create_engine(settings.db_url, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with SessionLocal() as db:
        yield db


@contextmanager
def session_scope() -> Iterator[Session]:
    """Session for background jobs and scripts. Commits on success."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    from casebook import models  # noqa: F401  (register tables)

    models.Base.metadata.create_all(engine)
    _add_case_sharing()
    _submissions_per_case()


def _add_case_sharing() -> None:
    """Databases made before cases were shared one by one get the column.
    Cases already in a shared subject when it was shared stay shared; cases
    written after that wait for the admin."""
    from sqlalchemy import inspect, text

    if "shared_at" in {c["name"] for c in inspect(engine).get_columns("cases")}:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE cases ADD COLUMN shared_at DATETIME"))
        conn.execute(text(
            "UPDATE cases SET shared_at = (SELECT s.approved_at FROM days d JOIN subjects s ON s.id = d.subject_id "
            "WHERE d.id = cases.day_id) "
            "WHERE day_id IN (SELECT d.id FROM days d JOIN subjects s ON s.id = d.subject_id "
            "WHERE s.status IN ('approved', 'live') AND s.approved_at IS NOT NULL "
            "AND (cases.created_at <= s.approved_at OR cases.origin = 'casebook'))"
        ))


def _submissions_per_case() -> None:
    """Databases made when a student could answer one case per day allow one
    answer per case instead. SQLite can't drop a constraint, so the table is
    rebuilt with foreign keys off (dropping it would otherwise null the links
    from activity)."""
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        row = cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone()
        if not row or "UNIQUE (student_id, day_id)" not in row[0]:
            return
        indexes = [r[0] for r in cur.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='submissions' AND sql IS NOT NULL")]
        new = (row[0].replace("CREATE TABLE submissions", "CREATE TABLE submissions_new", 1)
               .replace("UNIQUE (student_id, day_id)", "UNIQUE (student_id, case_id)"))
        raw.commit()
        cur.execute("PRAGMA foreign_keys=OFF")
        try:
            cur.execute("BEGIN")
            cur.execute(new)
            cur.execute("INSERT INTO submissions_new SELECT * FROM submissions")
            cur.execute("DROP TABLE submissions")
            cur.execute("ALTER TABLE submissions_new RENAME TO submissions")
            for sql in indexes:
                cur.execute(sql)
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        finally:
            cur.execute("PRAGMA foreign_keys=ON")
    finally:
        raw.close()
