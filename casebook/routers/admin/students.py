from fastapi import Request

from casebook.routers.deps import admin_router
from casebook.web import render

router = admin_router()


@router.get("/students")
def page(request: Request):
    return render(request, "admin/students.html")
