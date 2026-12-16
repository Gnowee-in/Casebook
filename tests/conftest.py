import os
import tempfile
from pathlib import Path

import pytest

# Use a throwaway data dir so tests never touch data/casebook.sqlite.
_tmp = tempfile.mkdtemp(prefix="casebook-test-")
os.environ["DATA_DIR"] = _tmp
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_MODEL"] = ""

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
        seed.run(db)
    return True
