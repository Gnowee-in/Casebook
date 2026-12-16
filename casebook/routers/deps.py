"""Router factories with the right guards applied."""

from fastapi import APIRouter, Depends

from casebook.auth import require_admin, require_student, verify_csrf


def admin_router() -> APIRouter:
    return APIRouter(prefix="/admin", dependencies=[Depends(require_admin), Depends(verify_csrf)])


def student_router() -> APIRouter:
    return APIRouter(prefix="/student", dependencies=[Depends(require_student), Depends(verify_csrf)])
