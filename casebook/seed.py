"""`python -m casebook.seed`: create the admin and a few student logins."""

import logging

from casebook.config import settings
from casebook.db import init_db, session_scope
from casebook.services import seed
from casebook.services.seed import DEMO_STUDENT_PASSWORD, DEMO_STUDENTS


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    init_db()
    with session_scope() as db:
        seed.run(db)
    print("Seed complete.")
    print(f"  Admin:    {settings.admin_email} / {settings.admin_password}")
    print(f"  Students: {DEMO_STUDENTS[0][1]} (and {len(DEMO_STUDENTS) - 1} more) / {DEMO_STUDENT_PASSWORD}")


if __name__ == "__main__":
    main()
