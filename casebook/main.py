"""FastAPI app: middleware, static files, routers and the job worker."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from casebook.auth import AuthRedirect
from casebook.config import settings
from casebook.db import init_db
from casebook.jobs.worker import worker
from casebook.routers import auth, jobs
from casebook.routers.admin import cases, marking, overview, rules, students, subjects, syllabus
from casebook.routers.student import cases as student_cases, home, results
from casebook.web import BASE_DIR, is_htmx, render


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    await worker.start()
    yield
    await worker.stop()


app = FastAPI(title="Casebook", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="casebook_session",
    same_site="lax",
    max_age=14 * 24 * 3600,
    https_only=settings.base_url.startswith("https"),
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.middleware("http")
async def _preload_cache(request: Request, call_next):
    """The htmx preload extension fetches a page on mousedown and relies on the
    browser cache to serve it on click. Only those preloaded responses are
    cacheable, and only for a few seconds, so nothing goes stale."""
    response = await call_next(request)
    if request.method == "GET" and request.headers.get("HX-Preloaded") == "true" and response.status_code == 200:
        response.headers["Cache-Control"] = "private, max-age=5"
        response.headers["Vary"] = "HX-Request"
    return response

app.include_router(auth.router)
app.include_router(jobs.router)
for module in (overview, syllabus, subjects, cases, rules, marking, students, home, student_cases, results):
    app.include_router(module.router)


@app.exception_handler(AuthRedirect)
async def _auth_redirect(request: Request, exc: AuthRedirect) -> Response:
    if is_htmx(request):
        return Response(status_code=200, headers={"HX-Redirect": exc.url})
    return RedirectResponse(exc.url, status_code=303)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException) -> Response:
    message = exc.detail if isinstance(exc.detail, str) else "Something went wrong."
    if is_htmx(request):
        import json

        return HTMLResponse(
            "",
            status_code=exc.status_code,
            headers={"HX-Trigger": json.dumps({"toast": {"message": message, "kind": "error"}})},
        )
    return render(
        request,
        "error.html",
        {"status": exc.status_code, "message": message},
        status_code=exc.status_code,
    )
