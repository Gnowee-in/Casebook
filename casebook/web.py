"""Template rendering and small HTMX helpers."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from casebook.auth import csrf_token
from casebook.config import settings
from casebook.icons import icon

BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
env = templates.env


# Filters -------------------------------------------------------------------

def fmt_date(value: datetime | None, fmt: str = "%d %b %Y") -> str:
    return value.strftime(fmt).lstrip("0") if value else ""


def fmt_datetime(value: datetime | None) -> str:
    return value.strftime("%d %b, %H:%M").lstrip("0") if value else ""


def timeago(value: datetime | None) -> str:
    if not value:
        return ""
    from casebook.models import utcnow

    secs = int((utcnow() - value).total_seconds())
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} min ago"
    if secs < 86400:
        hours = secs // 3600
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = secs // 86400
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days} days ago"
    return fmt_date(value)


def fmt_marks(value: float | int | None) -> str:
    if value is None:
        return "-"
    value = float(value)
    return str(int(value)) if value.is_integer() else f"{value:.1f}"


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def fmt_value(v: dict[str, Any]) -> str:
    """One expected number for display: 8900 Rs -> ₹8,900, 89 points -> 89 points."""
    value = v.get("value")
    if value is None:
        return ""
    num = f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
    unit = (v.get("unit") or "").strip()
    if unit.lower() in ("rs", "inr", "₹", "rupees"):
        text = f"₹{num}"
    elif unit == "%":
        text = f"{num}%"
    elif unit:
        text = f"{num} {unit}"
    else:
        text = num
    label = v.get("label")
    return f"{label}: {text}" if label else text


def expected_text(expected: dict[str, Any] | None) -> str:
    return " · ".join(fmt_value(v) for v in (expected or {}).get("values", []))


env.filters.update(date=fmt_date, datetime=fmt_datetime, timeago=timeago, marks=fmt_marks, expected=expected_text,
                   value=fmt_value)
env.globals.update(icon=icon, settings=settings, plural=plural)


# Rendering -----------------------------------------------------------------

def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def flash(request: Request, message: str, kind: str = "success") -> None:
    """Queue a toast for the next full page load."""
    items = list(request.session.get("flash", []))
    items.append({"message": message, "kind": kind})
    request.session["flash"] = items


def _pop_flashes(request: Request) -> list[dict[str, str]]:
    return request.session.pop("flash", []) if "flash" in request.session else []


def render(
    request: Request,
    name: str,
    ctx: dict[str, Any] | None = None,
    *,
    status_code: int = 200,
    toast: str | None = None,
    toast_kind: str = "success",
    trigger: dict[str, Any] | None = None,
) -> HTMLResponse:
    user = getattr(request.state, "user", None)
    context: dict[str, Any] = {
        "user": user,
        "csrf_token": csrf_token(request),
        "csrf_input": Markup(f'<input type="hidden" name="csrf_token" value="{csrf_token(request)}">'),
        "path": request.url.path,
        "ai_enabled": settings.ai_enabled,
        "flashes": lambda: _pop_flashes(request),
        "nav_counts": lambda: _nav_counts(user),
    }
    context.update(ctx or {})
    if is_htmx(request) and status_code in (400, 422):
        # A boosted form re-rendered with its errors. htmx does not swap 4xx
        # responses, so send it as 200 or the user would see nothing happen.
        status_code = 200
    response = templates.TemplateResponse(request, name, context, status_code=status_code)
    events = dict(trigger or {})
    if toast:
        events["toast"] = {"message": toast, "kind": toast_kind}
    if events:
        response.headers["HX-Trigger"] = json.dumps(events)
    return response


def redirect(request: Request, url: str, *, toast: str | None = None, toast_kind: str = "success",
             full: bool = False) -> Response:
    """Redirect that works for plain requests and HTMX requests.

    HTMX requests swap the new page into <body> without a reload. `full=True`
    forces a real page load: needed after sign-in and sign-out, because the
    CSRF token on <body> changes and a swap keeps the old <body> attributes.
    """
    if toast:
        flash(request, toast, toast_kind)
    if is_htmx(request):
        if full:
            return Response(status_code=200, headers={"HX-Redirect": url})
        location = {"path": url, "target": "body", "swap": "innerHTML show:window:top"}
        return Response(status_code=200, headers={"HX-Location": json.dumps(location)})
    return RedirectResponse(url, status_code=303)


def _nav_counts(user: Any) -> dict[str, int]:
    """Badge counts for the sidebar. Imported lazily to keep startup simple."""
    if user is None:
        return {}
    from casebook.services.nav import nav_counts

    return nav_counts(user)


def toast_response(message: str, kind: str = "error", status_code: int = 200) -> Response:
    """An empty HTMX response that only shows a toast."""
    return Response(status_code=status_code, headers={
        "HX-Trigger": json.dumps({"toast": {"message": message, "kind": kind}}), "HX-Reswap": "none"})
