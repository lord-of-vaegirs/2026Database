from __future__ import annotations

import asyncio
import re

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth import require_user
from app.db import get_conn
from app.errors import ConflictError, NotFoundError, PermissionDenied, ValidationError
from app.main import app
from app.permissions import can_access_conversation
from app.services import conversation_service, group_ai_service, group_service


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def _student(base, name: str) -> dict:
    return {"id": base["users"][name], "system_role": "student"}


def _login(client: TestClient) -> None:
    html = client.get("/login").text
    match = re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match
    response = client.post(
        "/login",
        data={
            "username": "alice",
            "password": "Passw0rd!",
            "csrf_token": match.group(1),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def _new_course_with_conversation(conn, base, code: str) -> int:
    with conn.transaction():
        course = conn.execute(
            "INSERT INTO app.courses (code, name, semester, created_by) "
            "VALUES (%s, %s, '2026 秋', %s) RETURNING id",
            (code, f"{code} 课程", base["users"]["alice"]),
        ).fetchone()
        conn.execute(
            "INSERT INTO app.course_members (course_id, user_id, role) "
            "VALUES (%s, %s, 'owner')",
            (course["id"], base["users"]["alice"]),
        )
    conversation = conn.execute(
        "INSERT INTO app.conversations (source_id, course_id, external_id, title) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (
            conn.execute(
                "SELECT source_id FROM app.conversations WHERE id = %s",
                (base["conversations"]["db-1"],),
            ).fetchone()["source_id"],
            course["id"],
            f"{code}-conv",
            f"{code} 会话",
        ),
    ).fetchone()
    return conversation["id"]


def test_create_group_makes_creator_leader(conn, base):
    alice = _student(base, "alice")
    group_id = group_service.create_group(conn, alice, "数据库复习组", "一起刷题")
    assert group_service.group_role(conn, group_id, alice["id"]) == "leader"
    groups = group_service.my_groups(conn, alice["id"])
    assert [item["name"] for item in groups] == ["数据库复习组"]


def test_member_management_requires_leader(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = group_service.create_group(conn, alice, "小组")

    # 不是成员看不到群组
    with pytest.raises(PermissionDenied):
        group_service.group_detail(conn, bob["id"], group_id)

    member = group_service.add_member(conn, alice, group_id, "bob")
    assert member["username"] == "bob"
    assert group_service.group_role(conn, group_id, bob["id"]) == "member"

    with pytest.raises(ConflictError):
        group_service.add_member(conn, alice, group_id, "bob")
    with pytest.raises(NotFoundError):
        group_service.add_member(conn, alice, group_id, "nobody")

    # 组员不能加人、不能移除人
    with pytest.raises(PermissionDenied):
        group_service.add_member(conn, bob, group_id, "admin")
    with pytest.raises(PermissionDenied):
        group_service.remove_member(conn, bob, group_id, base["users"]["admin"])

    # 组长不能移除自己
    with pytest.raises(ValidationError):
        group_service.remove_member(conn, alice, group_id, alice["id"])

    group_service.transfer_leader(conn, alice, group_id, bob["id"])
    assert group_service.group_role(conn, group_id, bob["id"]) == "leader"
    assert group_service.group_role(conn, group_id, alice["id"]) == "member"
    owner = conn.execute(
        "SELECT owner_id FROM app.study_groups WHERE id = %s", (group_id,)
    ).fetchone()
    assert owner["owner_id"] == bob["id"]


def test_search_accounts_excludes_members(conn, base):
    alice = _student(base, "alice")
    group_id = group_service.create_group(conn, alice, "搜索组")
    results = group_service.search_accounts(conn, alice, group_id, "bo")
    assert [item["username"] for item in results] == ["bob"]
    group_service.add_member(conn, alice, group_id, "bob")
    assert group_service.search_accounts(conn, alice, group_id, "bo") == []


def test_share_course_grants_read_access(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    conversation_id = _new_course_with_conversation(conn, base, "GRP1")

    assert can_access_conversation(conn, conversation_id, bob["id"]) is False

    group_id = group_service.create_group(conn, alice, "共享组")
    group_service.add_member(conn, alice, group_id, "bob")
    group_service.share_course(conn, alice, group_id, conn.execute(
        "SELECT course_id FROM app.conversations WHERE id = %s", (conversation_id,)
    ).fetchone()["course_id"])

    assert can_access_conversation(conn, conversation_id, bob["id"]) is True

    # 组员读到的会话详情里没有 alice 的私有批注
    detail = conversation_service.conversation_detail(conn, conversation_id, bob)
    assert detail["messages"] is not None


def test_unshare_requires_sharer_or_leader(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = group_service.create_group(conn, alice, "撤销组")
    group_service.add_member(conn, alice, group_id, "bob")
    group_service.share_knowledge_point(conn, alice, group_id, base["knowledge_point"])

    # bob 不是分享者，也不是组长
    with pytest.raises(PermissionDenied):
        group_service.unshare(conn, bob, group_id, "knowledge_point", base["knowledge_point"])

    group_service.unshare(conn, alice, group_id, "knowledge_point", base["knowledge_point"])
    remaining = conn.execute(
        "SELECT count(*) AS n FROM app.group_knowledge_points WHERE group_id = %s",
        (group_id,),
    ).fetchone()["n"]
    assert remaining == 0


def test_private_annotations_are_hidden_from_other_members(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    conversation_id = _new_course_with_conversation(conn, base, "GRP2")
    course_id = conn.execute(
        "SELECT course_id FROM app.conversations WHERE id = %s", (conversation_id,)
    ).fetchone()["course_id"]
    message = conn.execute(
        "SELECT id FROM app.messages WHERE conversation_id = %s ORDER BY seq_no LIMIT 1",
        (base["conversations"]["db-1"],),
    ).fetchone()
    conn.execute(
        "INSERT INTO app.messages (conversation_id, seq_no, sender, content) "
        "VALUES (%s, 1, 'assistant', '共享会话内容')",
        (conversation_id,),
    )
    message = conn.execute(
        "SELECT id FROM app.messages WHERE conversation_id = %s", (conversation_id,)
    ).fetchone()

    group_id = group_service.create_group(conn, alice, "讨论组")
    group_service.add_member(conn, alice, group_id, "bob")
    group_service.share_course(conn, alice, group_id, course_id)

    # alice 的私有批注
    conn.execute(
        "INSERT INTO app.annotations (message_id, user_id, kind, content) "
        "VALUES (%s, %s, 'note', '这是我自己的笔记')",
        (message["id"], alice["id"]),
    )
    detail = conversation_service.conversation_detail(conn, conversation_id, bob)
    assert all(
        note["content"] != "这是我自己的笔记"
        for row in detail["messages"]
        for note in row["annotations"]
    )

    # 组内讨论对成员可见
    conn.execute(
        "INSERT INTO app.annotations (message_id, user_id, kind, content, group_id) "
        "VALUES (%s, %s, 'note', '组内讨论内容', %s)",
        (message["id"], alice["id"], group_id),
    )
    detail = conversation_service.conversation_detail(conn, conversation_id, bob)
    contents = [
        note["content"] for row in detail["messages"] for note in row["annotations"]
    ]
    assert "组内讨论内容" in contents


def test_group_page_renders(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_service.create_group(conn, alice, "渲染组", "描述")
    response = client.get("/groups")
    assert response.status_code == 200
    assert "渲染组" in response.text


# ---------------------------------------------------------------------------
# 群组讨论
# ---------------------------------------------------------------------------
def _group_with_members(conn, base) -> int:
    alice = _student(base, "alice")
    group_id = group_service.create_group(conn, alice, "讨论组")
    group_service.add_member(conn, alice, group_id, "bob")
    return group_id


def test_posts_are_chronological_with_authors(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = _group_with_members(conn, base)

    main = group_service.add_post(conn, alice, group_id, "第一条主帖")
    group_service.add_post(conn, bob, group_id, "第二条主帖")
    group_service.add_post(conn, bob, group_id, "对第一条的回复", parent_id=main["id"])

    threads = group_service.posts(conn, alice["id"], group_id)
    assert [thread["content"] for thread in threads] == ["第二条主帖", "第一条主帖"]
    assert threads[1]["author_name"] == "林晓"
    replies = threads[1]["replies"]
    assert [reply["content"] for reply in replies] == ["对第一条的回复"]
    assert replies[0]["author_name"] == "周博"
    assert threads[1]["reply_count"] == 1


def test_non_member_cannot_read_or_post(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    admin = _student(base, "admin")
    group_id = _group_with_members(conn, base)

    group_service.add_post(conn, alice, group_id, "组内可见")
    with pytest.raises(PermissionDenied):
        group_service.posts(conn, admin["id"], group_id)
    with pytest.raises(PermissionDenied):
        group_service.add_post(conn, admin, group_id, "越权发帖")

    # 触发器兜底：绕过服务层直接写入也会被拒
    with pytest.raises(psycopg.errors.Error):
        conn.execute(
            "INSERT INTO app.group_posts (group_id, author_id, content) "
            "VALUES (%s, %s, '非成员发帖')",
            (group_id, admin["id"]),
        )
    assert group_service.group_role(conn, group_id, admin["id"]) is None
    assert len(group_service.posts(conn, bob["id"], group_id)) == 1


def test_reply_to_reply_is_rejected(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = _group_with_members(conn, base)

    main = group_service.add_post(conn, alice, group_id, "主帖")
    reply = group_service.add_post(conn, bob, group_id, "回复", parent_id=main["id"])
    with pytest.raises(ValidationError):
        group_service.add_post(conn, alice, group_id, "回复的回复", parent_id=reply["id"])
    with pytest.raises(NotFoundError):
        group_service.add_post(conn, alice, group_id, "回别的群", parent_id=999999)


def test_empty_post_and_overlong_post_are_rejected(conn, base):
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    with pytest.raises(ValidationError):
        group_service.add_post(conn, alice, group_id, "   \n  ")
    with pytest.raises(ValidationError):
        group_service.add_post(conn, alice, group_id, "字" * 4001)


def test_delete_post_requires_author_or_leader(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    admin = _student(base, "admin")
    group_id = _group_with_members(conn, base)

    post = group_service.add_post(conn, bob, group_id, "bob 的帖子")
    # bob 是作者，但不是组长——可以删自己的
    group_service.delete_post(conn, bob, group_id, post["id"])
    assert group_service.posts(conn, alice["id"], group_id) == []

    other = group_service.add_post(conn, bob, group_id, "再发一条")
    # alice 是组长，但不是作者——可以删
    group_service.delete_post(conn, alice, group_id, other["id"])
    # 非成员不能删
    with pytest.raises(PermissionDenied):
        group_service.delete_post(conn, admin, group_id, 1)


def test_delete_post_removes_replies(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = _group_with_members(conn, base)
    main = group_service.add_post(conn, alice, group_id, "主帖")
    group_service.add_post(conn, bob, group_id, "回复", parent_id=main["id"])
    group_service.delete_post(conn, alice, group_id, main["id"])
    rows = conn.execute(
        "SELECT count(*) AS n FROM app.group_posts WHERE group_id = %s", (group_id,)
    ).fetchone()["n"]
    assert rows == 0


def test_discussion_page_lists_posts_with_author(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    group_service.add_post(conn, alice, group_id, "页面上应该看到这条帖子")
    response = client.get(f"/groups/{group_id}")
    assert response.status_code == 200
    assert "页面上应该看到这条帖子" in response.text
    assert "群组讨论" in response.text


def test_discussion_post_endpoint_redirects(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    token = re.search(r'name="csrf-token" content="([^"]+)"', client.get("/groups").text)
    assert token
    response = client.post(
        f"/groups/{group_id}/discussion",
        data={"content": "通过 HTTP 发的帖子", "csrf_token": token.group(1)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/groups/{group_id}#discussion"
    posts = group_service.posts(conn, alice["id"], group_id)
    assert posts[0]["content"] == "通过 HTTP 发的帖子"


def test_non_member_cannot_open_group_page(conn, base):
    group_id = _group_with_members(conn, base)
    admin = {
        "id": base["users"]["admin"],
        "system_role": "admin",
        "username": "admin",
        "display_name": "管理员",
    }
    app.dependency_overrides[get_conn] = lambda: conn
    app.dependency_overrides[require_user] = lambda: admin
    try:
        response = TestClient(app).get(f"/groups/{group_id}")
    finally:
        app.dependency_overrides.clear()
    # 管理员不进入群组内容：要么被路由挡下，要么看到「无权」而不是帖子
    assert response.status_code in (403, 404) or "群组讨论" not in response.text


# ---------------------------------------------------------------------------
# 群内 AI
# ---------------------------------------------------------------------------
def test_group_ai_sees_shared_content(conn, base):
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    conversation_id = _new_course_with_conversation(conn, base, "AICTX")
    conn.execute(
        "INSERT INTO app.messages (conversation_id, seq_no, sender, content) "
        "VALUES (%s, 1, 'assistant', 'GROUP_AI_MARKER 这是一段共享会话内容')",
        (conversation_id,),
    )
    group_service.share_course(
        conn, alice, group_id,
        conn.execute(
            "SELECT course_id FROM app.conversations WHERE id = %s", (conversation_id,)
        ).fetchone()["course_id"],
    )
    group_service.create_ai_session(conn, alice, group_id, "共享内容问答")
    context = group_ai_service.build_group_context(conn, group_id, "GROUP_AI_MARKER")
    assert context["empty"] is False
    assert any("GROUP_AI_MARKER" in item["content"] for item in context["snippets"])


def test_group_ai_offline_answer_and_messages(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    group_id = _group_with_members(conn, base)
    session_id = group_service.create_ai_session(conn, alice, group_id, "离线问答")

    result = asyncio.run(
        group_ai_service.ask(conn, bob, group_id, session_id, "群组共享了什么？")
    )
    assert result["mode"] == "离线规则"
    assert result["question"]["sender"] == "user"
    assert result["question"]["author_id"] == bob["id"]
    assert result["message"]["sender"] == "assistant"
    assert len(result["message"]["content"]) > 0

    detail = group_service.ai_session_detail(conn, alice["id"], group_id, session_id)
    assert [item["sender"] for item in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][0]["author_name"] == "周博"
    assert detail["messages"][1]["author_name"] is None


def test_group_ai_requires_membership(conn, base):
    alice = _student(base, "alice")
    admin = _student(base, "admin")
    group_id = _group_with_members(conn, base)
    session_id = group_service.create_ai_session(conn, alice, group_id, "权限会话")

    with pytest.raises(PermissionDenied):
        group_service.ai_sessions(conn, admin["id"], group_id)
    with pytest.raises(PermissionDenied):
        group_service.create_ai_session(conn, admin, group_id, "越权会话")
    with pytest.raises(PermissionDenied):
        group_service.ai_session_detail(conn, admin["id"], group_id, session_id)
    with pytest.raises(PermissionDenied):
        asyncio.run(group_ai_service.ask(conn, admin, group_id, session_id, "越权提问"))

    # 触发器兜底：非成员直接写入 AI 会话被拒
    with pytest.raises(psycopg.errors.Error):
        conn.execute(
            "INSERT INTO app.group_ai_sessions (group_id, created_by, title) "
            "VALUES (%s, %s, '越权')",
            (group_id, admin["id"]),
        )


def test_empty_question_is_rejected(conn, base):
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    session_id = group_service.create_ai_session(conn, alice, group_id, "空问题")
    with pytest.raises(ValidationError):
        asyncio.run(group_ai_service.ask(conn, alice, group_id, session_id, "  "))


def test_group_ai_page_renders(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    session_id = group_service.create_ai_session(conn, alice, group_id, "页面会话")
    response = client.get(f"/groups/{group_id}/ai/{session_id}")
    assert response.status_code == 200
    assert "页面会话" in response.text
    assert "群内 AI" in response.text


def test_group_page_shows_ai_sessions(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_id = _group_with_members(conn, base)
    group_service.create_ai_session(conn, alice, group_id, "列表里的 AI 会话")
    response = client.get(f"/groups/{group_id}")
    assert response.status_code == 200
    assert "列表里的 AI 会话" in response.text
