"""PDF helpers: text per page, text-layer check and Q1..Qn answer splitting."""

import re
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

# A page with fewer visible characters than this has no real text layer.
MIN_PAGE_CHARS = 20

# "Q1", "Q1.", "Q1:", "Q 1", "Question 1", "QUESTION 1 -" at the start of a line.
HEADING_RE = re.compile(r"^[ \t]*(?:Q|Question)[ \t]*\.?[ \t]*([1-9])\b[ \t]*[.:)\-]?", re.IGNORECASE | re.MULTILINE)


@dataclass
class PdfCheck:
    pages: int
    size_bytes: int
    page_chars: list[int]
    text: str
    headings_found: list[int] = field(default_factory=list)
    missing_headings: list[int] = field(default_factory=list)
    error: str | None = None

    @property
    def empty_pages(self) -> list[int]:
        return [i + 1 for i, n in enumerate(self.page_chars) if n < MIN_PAGE_CHARS]

    @property
    def is_scanned(self) -> bool:
        """True when any page has no extractable text (scanned or image-only)."""
        return self.pages == 0 or bool(self.empty_pages)

    @property
    def ok(self) -> bool:
        return self.error is None and not self.is_scanned and not self.missing_headings


def page_texts(path: str | Path) -> list[str]:
    with pdfplumber.open(str(path)) as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


def find_headings(text: str) -> list[tuple[int, int, int]]:
    """Return (question number, heading start, answer start) for the first
    occurrence of each question heading, in document order."""
    seen: set[int] = set()
    found: list[tuple[int, int, int]] = []
    for m in HEADING_RE.finditer(text):
        n = int(m.group(1))
        if n in seen:
            continue
        seen.add(n)
        found.append((n, m.start(), m.end()))
    return found


def split_answers(text: str, questions: int = 4) -> dict[int, str]:
    """Split answer text by Q headings. Missing questions map to ""."""
    heads = [h for h in find_headings(text) if 1 <= h[0] <= questions]
    heads.sort(key=lambda h: h[1])
    answers = {n: "" for n in range(1, questions + 1)}
    for i, (n, _start, body_start) in enumerate(heads):
        end = heads[i + 1][1] if i + 1 < len(heads) else len(text)
        answers[n] = text[body_start:end].strip()
    return answers


def check_answer_pdf(path: str | Path, questions: int = 4) -> PdfCheck:
    path = Path(path)
    size = path.stat().st_size
    try:
        texts = page_texts(path)
    except Exception:  # pdfplumber raises several types for broken files
        return PdfCheck(pages=0, size_bytes=size, page_chars=[], text="", error="This file isn't a readable PDF.")
    chars = [len(re.sub(r"\s+", "", t)) for t in texts]
    full = "\n".join(texts)
    found = sorted({n for n, _s, _e in find_headings(full) if 1 <= n <= questions})
    missing = [n for n in range(1, questions + 1) if n not in found]
    return PdfCheck(
        pages=len(texts),
        size_bytes=size,
        page_chars=chars,
        text=full,
        headings_found=found,
        missing_headings=missing,
    )
