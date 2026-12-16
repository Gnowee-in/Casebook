"""Word answer template with the Q1..Qn headings the PDF check looks for."""

from io import BytesIO

from docx import Document
from docx.shared import Pt

from casebook.models import Case, User


def answer_template(case: Case, student: User | None = None) -> bytes:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    day = case.day
    doc.add_heading(f"{case.company}: {case.title}", level=1)
    meta = doc.add_paragraph()
    meta.add_run(f"{day.subject.code} {day.subject.title} · Day {day.n} · {day.topic}").italic = True
    if student is not None:
        doc.add_paragraph(f"Name: {student.name}")
    doc.add_paragraph(
        "Type your answer under each heading. Keep the headings exactly as they are (Q1, Q2 and so on), "
        "then save this file as a PDF and upload it. Show your working for calculations."
    )
    for q in case.questions:
        doc.add_heading(f"Q{q.n}", level=2)
        p = doc.add_paragraph()
        run = p.add_run(f"{q.text} [{q.marks} marks]")
        run.italic = True
        doc.add_paragraph("")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
