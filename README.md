# Casebook

AI case-study dashboard for the PG Diploma in Human Resource Management.

The admin uploads the course syllabus. The AI finds the subjects and days and
writes up to 10 case studies per day, each with a marking guide. The admin
reviews and edits them (by hand or by asking the AI), approves whole subjects
and manages the rules the AI learns from those edits. Students pick a case,
upload a typed PDF answer, the AI marks it and the teacher confirms the marks
before the student sees them.

Stack: FastAPI, Jinja2 and HTMX, LangGraph with OpenAI, SQLite (SQLAlchemy),
Tailwind CSS v4 (standalone CLI, no Node).

## Setup

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync          # install Python packages into .venv
make setup       # download the Tailwind CLI to bin/ and htmx to static/js/
make css         # build static/css/app.css
cp .env.example .env
make seed        # create the database with demo data
uv run uvicorn casebook.main:app --reload --port 8000
```

Sign in:

| Role    | Email                        | Password     |
|---------|------------------------------|--------------|
| Admin   | admin@casebook.local         | admin12345   |
| Student | neha.pillai@casebook.local   | student123   |

Four more demo students (arjun.mehta, fatima.shaikh, rahul.verma, priya.nair,
all `@casebook.local`) use the same password.

## OpenAI

Every AI step reads two values from `.env`:

```sh
OPENAI_API_KEY=sk-...
OPENAI_MODEL=<a chat model that supports structured JSON output>
```

Restart the server after changing them. Without them the app still runs: the
seed data is fully browsable, AI buttons are disabled with a note, the
syllabus is read by the built-in parser, and the teacher marks answers by hand.

## What the seed gives you

- The syllabus from `docs/HRM_2B__310725_2_1.pdf`: 10 subjects and 240 day
  slots. 2.5 has no topic for Day 16, and 2.3, 2.5 and 2.7 copy their
  description from the subject before. Both show as flags on the Syllabus page.
- The 20 casebook cases for 2.7 Strategic Reward and Incentive Management
  (`docs/Strategic_Reward_and_Incentive_Management_20_Day_.pdf`), one per day,
  with questions, marking criteria and the expected numbers for calculations.
  2.7 is approved, and today is 2.7 Day 9.
- Five starter rules (three for writing, two for marking).
- Marked answers for days 1 to 9, so the marking queue, results and overview
  have data. A few are flagged as low confidence.

`make reset-db && make seed` starts again from scratch.

## How it works

| Area | Where |
|------|-------|
| Syllabus reading (parser first, AI fallback) | `casebook/ai/graphs/syllabus.py`, `casebook/services/syllabus_parser.py` |
| Case writing (per-day fan-out, batches of 3, checked and retried) | `casebook/ai/graphs/casegen.py` |
| Ask AI to change a case | `casebook/ai/graphs/case_edit.py` |
| Rule suggestions from edits and mark changes | `casebook/ai/graphs/rule_suggest.py`, `casebook/services/rules.py` |
| Marking (per-question fan-out, numbers checked in code) | `casebook/ai/graphs/marking.py`, `casebook/services/calc_check.py` |
| Background jobs (in-process worker, SQLite queue, progress polling) | `casebook/jobs/` |
| Answer PDF checks (text layer, Q1 to Q4 headings) | `casebook/services/pdf.py` |

Long jobs are checkpointed with LangGraph's SQLite saver
(`data/checkpoints.sqlite`), so case writing picks up where it stopped after a
restart.

When the syllabus is uploaded, the admin chooses which subjects the AI writes
cases for. The default is the first subject only, to keep the first run cheap.
Each subject page has buttons to write the rest.

## Settings

See `.env.example`. The ones you're most likely to change:

- `SECRET_KEY`: set a long random string outside local use.
- `BASE_URL`: used in invite links.
- `LOW_CONFIDENCE` (default 0.6): a question the AI marks below this flags the
  answer for the teacher.
- `AI_CONCURRENCY` (default 4): parallel AI calls during case writing and marking.
- `SMTP_*`: send student invites by email. Without SMTP the admin is shown the
  invite link to share.

## Tests

```sh
make test
```

The AI graphs are tested with a fake model, so the tests never call OpenAI.

## Notes

- The database schema is created on start-up (`create_all`). There are no
  migrations yet: after a model change, run `make reset-db && make seed`.
- Uploads (syllabus, style samples, answers) are stored under `data/uploads/`.
- `design/` holds the exported design screens the UI follows.
