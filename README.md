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

Works on Linux and macOS. You need git, make, curl and
[uv](https://docs.astral.sh/uv/). uv installs a suitable Python (3.12 or newer)
itself. To install uv:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```

Then, from a fresh clone:

```sh
git clone https://github.com/Gnowee-in/Casebook.git
cd Casebook

uv sync          # install Python packages into .venv
make setup       # download the Tailwind CLI to bin/, htmx and its preload extension to static/js/
make css         # build casebook/static/css/app.css

cp .env.example .env
KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")
sed -i.bak "s/^SECRET_KEY=.*/SECRET_KEY=$KEY/" .env && rm .env.bak

make seed        # create the database and the logins
uv run uvicorn casebook.main:app --reload --port 8000
```

Open http://localhost:8000. To reach it from another machine, add
`--host 0.0.0.0` and set `BASE_URL` in `.env` to that address.

None of these are in the repo, so every fresh clone needs the steps above: the
Tailwind CLI, htmx, the built CSS, `.env` and the database (`data/`).

Sign in:

| Role    | Email                        | Password     |
|---------|------------------------------|--------------|
| Admin   | admin@casebook.local         | admin12345   |
| Student | neha.pillai@casebook.local   | student123   |

Four more demo students (arjun.mehta, fatima.shaikh, rahul.verma, priya.nair,
all `@casebook.local`) use the same password.

These passwords are public. If the server can be reached from the internet,
set `ADMIN_PASSWORD` in `.env` before `make seed`, and change the student
passwords.

To check the install, run `uv run pytest`. All tests should pass without an
OpenAI key.

## OpenAI

Every AI step reads two values from `.env`:

```sh
OPENAI_API_KEY=sk-...
OPENAI_MODEL=<a chat model that supports structured JSON output>
```

`gpt-4.1-mini` is the model the app was tested with. Never commit `.env`; it is
gitignored.

Restart the server after changing them. Without them the app still runs: AI
buttons are disabled with a note, the syllabus is read by the built-in parser,
and the teacher marks answers by hand.

## What the seed gives you

Only logins: the admin and five students (`neha.pillai`, `arjun.mehta`,
`fatima.shaikh`, `rahul.verma`, `priya.nair`, all `@casebook.local` with
password `student123`). There is no syllabus, case, rule or answer until you
make one in the app:

1. Sign in as admin and upload the syllabus PDF on the Syllabus page. For a
   cheap test use `docs/HRM_2B_pages_1-4.pdf` (subject 2.1 only) with 1 case
   per day.
2. Review the subject's cases and approve it. Students only see approved
   subjects up to today's day.
3. Sign in as a student, pick today's case and upload a typed PDF answer.
   `docs/test_answer_day1_*.pdf` are sample answers, but each fits only the
   case it was written for. Cases are written fresh by the AI on every
   install, so you will usually need to write your own.
4. Back as admin, confirm the marks under Marking.

The test suite loads a fuller data set (the parsed syllabus, the 2.7 casebook,
starter rules and marked answers) from `seed/` into its own temporary database.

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
