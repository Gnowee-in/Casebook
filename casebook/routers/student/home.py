from fastapi import Request

from casebook.routers.deps import student_router
from casebook.web import render

router = student_router()


@router.get("")
def page(request: Request):
    return render(request, "student/home.html")
