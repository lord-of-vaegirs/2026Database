from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..auth import require_learner, require_user, verify_csrf
from ..db import get_conn
from ..errors import NotFoundError
from ..services import group_ai_service, group_service
from ..web import add_flash, form_text, render

router = APIRouter()


def _require_student(user: dict) -> None:
    require_learner(user, "管理员不进入群组与课程内容")


def _to_int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


@router.get("/groups")
def group_index(request: Request, user=Depends(require_user), conn=Depends(get_conn)):
    _require_student(user)
    return render(request, "groups/index.html", groups=group_service.my_groups(conn, user["id"]))


@router.post("/groups")
async def group_create(
    request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_id = group_service.create_group(
        conn, user, str(form_text(form, "name") or ""), form_text(form, "description")
    )
    add_flash(request, "群组已创建，你是组长", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.get("/groups/{group_id}")
def group_page(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    data = group_service.group_detail(conn, user["id"], group_id)
    return render(
        request,
        "groups/detail.html",
        **data,
        shareable_conversations=group_service.shareable_conversations(
            conn, user["id"], group_id
        ),
        shareable_points=group_service.shareable_points(conn, user["id"], group_id),
        board=group_service.mastery_board(conn, user["id"], group_id),
        threads=group_service.posts(conn, user["id"], group_id),
        ai_sessions=group_service.ai_sessions(conn, user["id"], group_id),
        ai_enabled=group_ai_service.enabled(conn),
        ai_mode_label=group_ai_service.mode_label(conn),
    )


# ---------------------------------------------------------------------------
# 群组讨论：群组自己的时间线，不再挂在某条消息下面
# ---------------------------------------------------------------------------
@router.post("/groups/{group_id}/discussion")
async def group_discussion_post(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.add_post(
        conn,
        user,
        group_id,
        form_text(form, "content"),
        parent_id=_to_int(form_text(form, "parent_id")),
    )
    return RedirectResponse(f"/groups/{group_id}#discussion", status_code=303)


@router.post("/groups/{group_id}/discussion/{post_id}/delete")
async def group_discussion_delete(
    group_id: int,
    post_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.delete_post(conn, user, group_id, post_id)
    add_flash(request, "讨论已删除", "success")
    return RedirectResponse(f"/groups/{group_id}#discussion", status_code=303)


# ---------------------------------------------------------------------------
# 群内 AI：成员提问，回答对整个群组可见
# ---------------------------------------------------------------------------
@router.post("/groups/{group_id}/ai")
async def group_ai_create(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    session_id = group_service.create_ai_session(
        conn, user, group_id, form_text(form, "title")
    )
    return RedirectResponse(f"/groups/{group_id}/ai/{session_id}", status_code=303)


@router.get("/groups/{group_id}/ai/{session_id}")
def group_ai_page(
    group_id: int,
    session_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    detail = group_service.group_detail(conn, user["id"], group_id)
    data = group_service.ai_session_detail(conn, user["id"], group_id, session_id)
    return render(
        request,
        "groups/ai.html",
        group=detail["group"],
        role=detail["role"],
        session=data["session"],
        messages=data["messages"],
        shared_points=group_ai_service.shared_knowledge_points(conn, group_id),
        ai_enabled=group_ai_service.enabled(conn),
        ai_mode_label=group_ai_service.mode_label(conn),
    )


@router.post("/groups/{group_id}/ai/{session_id}/message")
async def group_ai_message(
    group_id: int,
    session_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    result = await group_ai_service.ask(
        conn, user, group_id, session_id, str(form_text(form, "content") or "")
    )
    add_flash(request, f"已生成回答（{result['mode']}）", "success")
    return RedirectResponse(f"/groups/{group_id}/ai/{session_id}", status_code=303)


@router.post("/groups/{group_id}/edit")
async def group_edit(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.update_group(
        conn,
        user,
        group_id,
        name=form_text(form, "name"),
        description=form_text(form, "description"),
    )
    add_flash(request, "群组信息已更新", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/groups/{group_id}/delete")
async def group_delete(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.delete_group(conn, user, group_id)
    add_flash(request, "群组已删除", "success")
    return RedirectResponse("/groups", status_code=303)


@router.post("/groups/{group_id}/members")
async def member_add(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    member = group_service.add_member(
        conn, user, group_id, str(form_text(form, "username") or "")
    )
    add_flash(request, f"已加入 {member['display_name']}", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/groups/{group_id}/members/{member_id}/remove")
async def member_remove(
    group_id: int,
    member_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.remove_member(conn, user, group_id, member_id)
    add_flash(request, "成员已移除", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/groups/{group_id}/leader")
async def leader_transfer(
    group_id: int, request: Request, user=Depends(require_user), conn=Depends(get_conn)
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    member_id = _to_int(form_text(form, "member_id"))
    if member_id is None:
        raise NotFoundError("请选择新的组长")
    group_service.transfer_leader(conn, user, group_id, member_id)
    add_flash(request, "组长已转移", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/groups/{group_id}/shares/{kind}")
async def share_create(
    group_id: int,
    kind: str,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    if kind == "course":
        course_id = _to_int(form_text(form, "course_id"))
        if course_id is None:
            raise NotFoundError("请选择课程")
        group_service.share_course(conn, user, group_id, course_id)
    elif kind == "conversation":
        conversation_id = _to_int(form_text(form, "conversation_id"))
        if conversation_id is None:
            raise NotFoundError("请选择会话")
        group_service.share_conversation(conn, user, group_id, conversation_id)
    elif kind == "knowledge_point":
        point_id = _to_int(form_text(form, "knowledge_point_id"))
        if point_id is None:
            raise NotFoundError("请选择知识点")
        group_service.share_knowledge_point(conn, user, group_id, point_id)
    else:
        raise NotFoundError("共享类型无效")
    add_flash(request, "已共享到群组", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/groups/{group_id}/shares/{kind}/{resource_id}/remove")
async def share_remove(
    group_id: int,
    kind: str,
    resource_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_service.unshare(conn, user, group_id, kind, resource_id)
    add_flash(request, "已撤销共享", "success")
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


# ---------------------------------------------------------------------------
# 会话页：分享到群组 + 组内讨论（批注线程）
# ---------------------------------------------------------------------------
@router.post("/conversations/{conversation_id}/share")
async def share_conversation(
    conversation_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_id = _to_int(form_text(form, "group_id"))
    if group_id is None:
        raise NotFoundError("请选择群组")
    group_service.share_conversation(conn, user, group_id, conversation_id)
    add_flash(request, "已共享到群组", "success")
    return RedirectResponse(f"/conversations/{conversation_id}", status_code=303)


@router.post("/conversations/{conversation_id}/discussion")
async def add_discussion(
    conversation_id: int,
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    form = await request.form()
    verify_csrf(request, form_text(form, "csrf_token"))
    group_id = _to_int(form_text(form, "group_id"))
    message_id = _to_int(form_text(form, "message_id"))
    parent_id = _to_int(form_text(form, "parent_id"))
    content = " ".join(str(form_text(form, "content") or "").split())
    if group_id is None or message_id is None:
        raise NotFoundError("缺少群组或消息")
    if not content:
        add_flash(request, "回复内容不能为空", "error")
        return RedirectResponse(f"/conversations/{conversation_id}", status_code=303)

    allowed = {row["id"] for row in group_service.groups_for_conversation(
        conn, user["id"], conversation_id
    )}
    if group_id not in allowed:
        raise NotFoundError("该会话没有共享到你选择的群组")

    conn.execute(
        """
        INSERT INTO app.annotations
            (message_id, user_id, kind, content, group_id, parent_id)
        VALUES (%s, %s, 'note', %s, %s, %s)
        """,
        (message_id, user["id"], content[:4000], group_id, parent_id),
    )
    add_flash(request, "已发送到组内讨论", "success")
    return RedirectResponse(f"/conversations/{conversation_id}#m", status_code=303)


@router.get("/api/groups/search")
def search_accounts(
    request: Request,
    user=Depends(require_user),
    conn=Depends(get_conn),
):
    _require_student(user)
    group_id = _to_int(request.query_params.get("group_id"))
    query = request.query_params.get("q") or ""
    if group_id is None:
        raise NotFoundError("缺少群组")
    rows = group_service.search_accounts(conn, user, group_id, query)
    return JSONResponse({"items": rows})
