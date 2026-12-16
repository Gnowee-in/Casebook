"""Student invites: a signed link to set a password, sent by SMTP when it's
configured. Without SMTP the link is logged and shown to the admin."""

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from casebook.config import settings
from casebook.models import User, utcnow

log = logging.getLogger("casebook.mail")
INVITE_DAYS = 7
_serializer = URLSafeTimedSerializer(settings.secret_key, salt="invite")


def invite_token(user: User) -> str:
    # The password hash prefix makes the link stop working once it's used.
    return _serializer.dumps({"uid": user.id, "h": user.password_hash[-12:]})


def read_invite(token: str) -> dict | None:
    try:
        return _serializer.loads(token, max_age=INVITE_DAYS * 86400)
    except (BadSignature, SignatureExpired):
        return None


def invite_link(user: User) -> str:
    return f"{settings.base_url.rstrip('/')}/invite/{invite_token(user)}"


@dataclass
class InviteResult:
    sent: bool
    link: str
    error: str | None = None


def send_invite(user: User) -> InviteResult:
    link = invite_link(user)
    user.invited_at = utcnow()
    if not settings.smtp_host:
        log.info("Invite for %s: %s", user.email, link)
        return InviteResult(sent=False, link=link)
    msg = EmailMessage()
    msg["Subject"] = "Your Casebook account"
    msg["From"] = settings.smtp_from
    msg["To"] = user.email
    msg.set_content(
        f"Hello {user.name.split(' ')[0]},\n\n"
        "You've been added to Casebook for the PG Diploma in HRM. Open this link to set your password, "
        f"then sign in on the Student tab:\n\n{link}\n\nThe link works for {INVITE_DAYS} days.\n"
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            if settings.smtp_tls:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        log.warning("Couldn't send invite to %s: %s", user.email, exc)
        return InviteResult(sent=False, link=link, error=str(exc))
    return InviteResult(sent=True, link=link)
