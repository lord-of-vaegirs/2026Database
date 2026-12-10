from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..auth import require_learner, require_user
from ..db import get_conn
from ..services import nebula_service
from ..web import render

router = APIRouter()


def _require_student(user: dict) -> None:
    require_learner(user, "管理员不进入课程内容")


@router.get("/nebula")
def nebula_index(request: Request, user=Depends(require_user), conn=Depends(get_conn)):
    """导航入口：先挑课程。只有一门课时直接进去。"""
    _require_student(user)
    courses = nebula_service.readable_courses(conn, user["id"])
    if len(courses) == 1:
        return RedirectResponse(f"/courses/{courses[0]['id']}/nebula", status_code=303)
    return render(request, "nebula/index.html", courses=courses)


@router.get("/courses/{course_id}/nebula")
def nebula_course(
    course_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    data = nebula_service.course_nebula(conn, course_id, user)
    return render(
        request,
        "nebula/course.html",
        nebula=data,
        course=data["course"],
        role=data["role"],
        courses=nebula_service.readable_courses(conn, user["id"]),
    )


@router.get("/api/courses/{course_id}/nebula")
def nebula_data(course_id: int, user=Depends(require_user), conn=Depends(get_conn)):
    _require_student(user)
    return JSONResponse(nebula_service.course_nebula(conn, course_id, user))
