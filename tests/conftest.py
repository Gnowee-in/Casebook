import os
import tempfile
from pathlib import Path

import pytest

# Use a throwaway data dir so tests never touch data/casebook.sqlite.
_tmp = tempfile.mkdtemp(prefix="casebook-test-")
os.environ["DATA_DIR"] = _tmp
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_MODEL"] = ""

# Settings skip empty env values and would fall back to the developer's .env,
# so switch the real model off on the settings object itself. Tests that need
# AI patch in a fake model.
from casebook.config import settings as _settings  # noqa: E402

_settings.openai_api_key = ""
_settings.openai_model = ""
_settings.smtp_host = ""

ROOT = Path(__file__).resolve().parent.parent
SYLLABUS_PDF = ROOT / "docs" / "HRM_2B__310725_2_1.pdf"


@pytest.fixture(scope="session")
def parsed_syllabus():
    from casebook.services.syllabus_parser import parse_syllabus

    if not SYLLABUS_PDF.exists():
        pytest.skip("docs/HRM_2B__310725_2_1.pdf not present")
    return parse_syllabus(SYLLABUS_PDF)


def make_pdf(path: Path, pages: list[str] | None = None, image_only: bool = False) -> Path:
    """Write a small PDF for tests. image_only draws shapes with no text layer."""
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    for body in pages or [""]:
        pdf.add_page()
        if image_only:
            pdf.rect(20, 20, 150, 200, style="F")
        else:
            pdf.multi_cell(0, 8, body)
    pdf.output(str(path))
    return path


@pytest.fixture(scope="session")
def seeded():
    """A database with the seed data loaded (admin, students, syllabus, 2.7 cases)."""
    from casebook.db import init_db, session_scope
    from casebook.services import seed

    init_db()
    with session_scope() as db:
        seed.run(db, demo=True)
    return True


def _csrf(html: str) -> str:
    import re

    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


@pytest.fixture(scope="session")
def admin_client(seeded):
    from fastapi.testclient import TestClient

    from casebook.main import app

    with TestClient(app) as client:
        token = _csrf(client.get("/login").text)
        r = client.post("/login", data={"email": "admin@casebook.local", "password": "admin12345", "role": "admin",
                                        "csrf_token": token}, follow_redirects=False)
        assert r.status_code == 303
        client.headers["X-CSRF-Token"] = _csrf(client.get("/admin/rules").text)
        yield client


@pytest.fixture(scope="session")
def student_client(seeded):
    from fastapi.testclient import TestClient

    from casebook.main import app

    with TestClient(app) as client:
        token = _csrf(client.get("/login").text)
        r = client.post("/login", data={"email": "neha.pillai@casebook.local", "password": "student123",
                                        "role": "student", "csrf_token": token}, follow_redirects=False)
        assert r.status_code == 303
        client.headers["X-CSRF-Token"] = _csrf(client.get("/student").text)
        yield client
