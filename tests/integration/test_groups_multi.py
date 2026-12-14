from __future__ import annotations

import re

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.db import get_conn
from app.errors import NotFoundError, PermissionDenied, ValidationError
from app.main import app
from app.permissions import can_access_conversation
from app.services import group_ai_service, group_service


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def _student(base, name: str) -> dict:
    return {"id": base["users"][name], "system_role": "student"}


def _login(client: TestClient, username: str = "alice") -> None:
    html = client.get("/login").text
    match = re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match
    response = client.post(
        "/login",
        data={
            "username": username,
            "password": "Passw0rd!",
            "csrf_token": match.group(1),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def _csrf(client: TestClient) -> str:
    match = re.search(r'name="csrf-token" content="([^"]+)"', client.get("/groups").text)
    assert match
    return match.group(1)


def _add_student(conn, base, username: str = "carol", display_name: str = "卡罗") -> dict:
    row = conn.execute(
        "INSERT INTO app.users (username, password_hash, display_name, system_role) "
        "VALUES (%s, %s, %s, 'student') RETURNING id",
        (username, hash_password("Passw0rd!"), display_name),
    ).fetchone()
    base["users"][username] = row["id"]
    return {"id": row["id"], "system_role": "student", "username": username}


def _new_course_with_conversation(conn, base, code: str) -> tuple[int, int]:
    """alice 独占的课程 + 会话，bob / carol 都不是课程成员。"""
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
    return course["id"], conversation["id"]


def _group_with_three(conn, base) -> tuple[int, dict, dict, dict]:
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    carol = _add_student(conn, base)
    group_id = group_service.create_group(conn, alice, "三人复习组")
    group_service.add_member(conn, alice, group_id, "bob")
    group_service.add_member(conn, alice, group_id, "carol")
    return group_id, alice, bob, carol


def test_three_member_roles_and_leader_transfer(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)

    detail = group_service.group_detail(conn, alice["id"], group_id)
    assert len(detail["members"]) == 3
    assert {item["username"] for item in detail["members"]} == {"alice", "bob", "carol"}

    with pytest.raises(PermissionDenied):
        group_service.add_member(conn, bob, group_id, "admin")
    with pytest.raises(PermissionDenied):
        group_service.remove_member(conn, carol, group_id, bob["id"])

    group_service.transfer_leader(conn, alice, group_id, carol["id"])
    assert group_service.group_role(conn, group_id, carol["id"]) == "leader"
    assert group_service.group_role(conn, group_id, alice["id"]) == "member"
    owner = conn.execute(
        "SELECT owner_id FROM app.study_groups WHERE id = %s", (group_id,)
    ).fetchone()
    assert owner["owner_id"] == carol["id"]

    # 老组长降为组员后不能再管理成员；新组长可以移除原组长
    with pytest.raises(PermissionDenied):
        group_service.add_member(conn, alice, group_id, "admin")
    group_service.remove_member(conn, carol, group_id, bob["id"])
    with pytest.raises(PermissionDenied):
        group_service.group_detail(conn, bob["id"], group_id)
    assert group_service.my_groups(conn, bob["id"]) == []
    assert len(group_service.group_detail(conn, carol["id"], group_id)["members"]) == 2


def test_removed_member_loses_shared_course_and_group_ai(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    # 用 alice 独占的课程，确保 bob 的访问只来自群组共享
    course_id, conversation_id = _new_course_with_conversation(conn, base, "NET")
    group_service.share_course(conn, alice, group_id, course_id)

    assert can_access_conversation(conn, conversation_id, bob["id"]) is True
    assert can_access_conversation(conn, conversation_id, carol["id"]) is True

    group_service.remove_member(conn, alice, group_id, bob["id"])
    assert can_access_conversation(conn, conversation_id, bob["id"]) is False
    assert can_access_conversation(conn, conversation_id, carol["id"]) is True
    with pytest.raises(PermissionDenied):
        group_service.group_detail(conn, bob["id"], group_id)
    with pytest.raises(PermissionDenied):
        group_service.posts(conn, bob["id"], group_id)

    session_id = group_service.create_ai_session(conn, alice, group_id, "三人会话")
    with pytest.raises(PermissionDenied):
        group_service.ai_session_detail(conn, bob["id"], group_id, session_id)


def test_group_mastery_uses_current_members_and_suppresses_small_samples(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    course_id = base["courses"]["DB"]
    point_id = base["knowledge_point"]
    conn.execute(
        "INSERT INTO app.course_members (course_id, user_id, role) VALUES (%s, %s, 'viewer')",
        (course_id, carol["id"]),
    )
    second = conn.execute(
        "INSERT INTO app.knowledge_points (course_id, name, origin, created_by) "
        "VALUES (%s, '三人组测试知识点', 'manual', %s) RETURNING id",
        (course_id, alice["id"]),
    ).fetchone()["id"]
    group_service.share_course(conn, alice, group_id, course_id)

    for uid, score in ((alice["id"], 4), (bob["id"], 6), (carol["id"], 8)):
        conn.execute(
            "INSERT INTO app.knowledge_mastery "
            "(user_id, course_id, knowledge_point_id, score, last_score, sample_count) "
            "VALUES (%s, %s, %s, %s, %s, 1)",
            (uid, course_id, point_id, score, score),
        )
    conn.execute(
        "INSERT INTO app.knowledge_mastery "
        "(user_id, course_id, knowledge_point_id, score, last_score, sample_count) "
        "VALUES (%s, %s, %s, 10, 10, 1)",
        (alice["id"], course_id, second),
    )

    board = group_service.mastery_board(conn, alice["id"], group_id)
    course = next(item for item in board["courses"] if item["code"] == "DB")
    points = {item["knowledge_point_id"]: item for item in course["points"]}
    assert points[point_id]["rated_members"] == 3
    assert points[point_id]["average"] == 6.0
    assert second not in points
    assert course["insufficient"] >= 1
    assert board["average"] == 6.0

    # 移除 carol 后只剩 2 人，仍显示但平均分变化
    group_service.remove_member(conn, alice, group_id, carol["id"])
    board = group_service.mastery_board(conn, alice["id"], group_id)
    course = next(item for item in board["courses"] if item["code"] == "DB")
    points = {item["knowledge_point_id"]: item for item in course["points"]}
    assert points[point_id]["rated_members"] == 2
    assert points[point_id]["average"] == 5.0

    # 只剩 1 人时不再展示分数
    group_service.remove_member(conn, alice, group_id, bob["id"])
    board = group_service.mastery_board(conn, alice["id"], group_id)
    course = next(item for item in board["courses"] if item["code"] == "DB")
    assert point_id not in {item["knowledge_point_id"] for item in course["points"]}
    assert board["average"] is None


def test_two_groups_isolate_posts_and_ai_context(conn, base):
    alice = _student(base, "alice")
    bob = _student(base, "bob")
    carol = _add_student(conn, base)
    group_a = group_service.create_group(conn, alice, "A 组")
    group_b = group_service.create_group(conn, alice, "B 组")
    group_service.add_member(conn, alice, group_a, "bob")
    group_service.add_member(conn, alice, group_b, "carol")

    group_service.add_post(conn, alice, group_a, "只属于 A 的帖子")
    group_service.add_post(conn, alice, group_b, "只属于 B 的帖子")
    assert [item["content"] for item in group_service.posts(conn, bob["id"], group_a)] == [
        "只属于 A 的帖子"
    ]
    with pytest.raises(PermissionDenied):
        group_service.posts(conn, bob["id"], group_b)
    with pytest.raises(PermissionDenied):
        group_service.posts(conn, carol["id"], group_a)

    group_service.share_course(conn, alice, group_a, base["courses"]["DB"])
    group_service.share_course(conn, alice, group_b, base["courses"]["OS"])
    conn.execute(
        "INSERT INTO app.messages (conversation_id, seq_no, sender, content) "
        "VALUES (%s, 5, 'assistant', 'MULTI_MARKER_A 只属于 A 的共享内容')",
        (base["conversations"]["db-1"],),
    )
    conn.execute(
        "INSERT INTO app.messages (conversation_id, seq_no, sender, content) "
        "VALUES (%s, 2, 'assistant', 'MULTI_MARKER_B 只属于 B 的共享内容')",
        (base["conversations"]["os-1"],),
    )

    context_a = group_ai_service.build_group_context(conn, group_a, "MULTI_MARKER")
    context_b = group_ai_service.build_group_context(conn, group_b, "MULTI_MARKER")
    text_a = " ".join(item["content"] for item in context_a["snippets"])
    text_b = " ".join(item["content"] for item in context_b["snippets"])
    assert "MULTI_MARKER_A" in text_a and "MULTI_MARKER_B" not in text_a
    assert "MULTI_MARKER_B" in text_b and "MULTI_MARKER_A" not in text_b


def test_member_shares_course_and_leader_unshares(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    os_course = base["courses"]["OS"]
    os_conversation = base["conversations"]["os-1"]

    # bob 是 OS 课程的 editor，可以在组内共享；carol 因此获得只读访问
    assert os_course in {
        item["id"] for item in group_service.shareable_courses(conn, bob["id"], group_id)
    }
    group_service.share_course(conn, bob, group_id, os_course)
    assert can_access_conversation(conn, os_conversation, carol["id"]) is True
    assert os_course not in {
        item["id"] for item in group_service.shareable_courses(conn, bob["id"], group_id)
    }

    # 组长可以撤销别人分享的资源，carol 的派生访问随之消失
    group_service.unshare(conn, alice, group_id, "course", os_course)
    assert can_access_conversation(conn, os_conversation, carol["id"]) is False


def test_group_derived_conversation_cannot_be_reshared(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    course_id, conversation_id = _new_course_with_conversation(conn, base, "NET")
    group_service.share_course(conn, alice, group_id, course_id)

    # bob 因为群组共享才能读到这个会话，但它不该出现在可分享列表里
    assert can_access_conversation(conn, conversation_id, bob["id"]) is True
    assert conversation_id not in {
        item["id"]
        for item in group_service.shareable_conversations(conn, bob["id"], group_id)
    }

    other = group_service.create_group(conn, bob, "bob 的另一个组")
    with pytest.raises(PermissionDenied):
        group_service.share_conversation(conn, bob, other, conversation_id)

    # 课程所有者有直接访问权，把 bob 加进另一个组后就可以正常分享
    group_service.add_member(conn, bob, other, "alice")
    group_service.share_conversation(conn, alice, other, conversation_id)
    group_service.add_member(conn, bob, other, "carol")
    assert can_access_conversation(conn, conversation_id, carol["id"]) is True


def test_delete_group_cascades_posts_sessions_and_shares(conn, base):
    group_id, alice, bob, _carol = _group_with_three(conn, base)
    group_service.add_post(conn, bob, group_id, "删除前的帖子")
    group_service.create_ai_session(conn, alice, group_id, "删除前的 AI 会话")
    group_service.share_course(conn, alice, group_id, base["courses"]["DB"])

    with pytest.raises(PermissionDenied):
        group_service.delete_group(conn, bob, group_id)

    group_service.delete_group(conn, alice, group_id)
    counts = conn.execute(
        """
        SELECT (SELECT count(*) FROM app.study_groups WHERE id = %s) AS groups,
               (SELECT count(*) FROM app.group_posts WHERE group_id = %s) AS posts,
               (SELECT count(*) FROM app.group_ai_sessions WHERE group_id = %s) AS sessions,
               (SELECT count(*) FROM app.group_courses WHERE group_id = %s) AS courses,
               (SELECT count(*) FROM app.group_members WHERE group_id = %s) AS members
        """,
        (group_id, group_id, group_id, group_id, group_id),
    ).fetchone()
    assert dict(counts) == {
        "groups": 0,
        "posts": 0,
        "sessions": 0,
        "courses": 0,
        "members": 0,
    }
    with pytest.raises(PermissionDenied):
        group_service.group_detail(conn, bob["id"], group_id)


def test_leader_row_is_protected_until_group_is_deleted(conn, base):
    group_id, alice, _bob, _carol = _group_with_three(conn, base)

    # 直接删 leader 行仍然被触发器拦住
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "DELETE FROM app.group_members WHERE group_id = %s AND user_id = %s",
            (group_id, alice["id"]),
        )

    # 删除群组本身时，级联清理 leader 行不应再被拦住
    conn.execute("DELETE FROM app.study_groups WHERE id = %s", (group_id,))
    assert (
        conn.execute(
            "SELECT count(*) AS n FROM app.group_members WHERE group_id = %s", (group_id,)
        ).fetchone()["n"]
        == 0
    )


def test_sql_triggers_block_cross_group_writes(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    admin = _student(base, "admin")

    # 非成员直接发帖
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO app.group_posts (group_id, author_id, content) "
            "VALUES (%s, %s, '非成员越权发帖')",
            (group_id, admin["id"]),
        )

    main = group_service.add_post(conn, alice, group_id, "主帖")
    reply = group_service.add_post(conn, bob, group_id, "回复", parent_id=main["id"])

    # 回复不能跨群
    other = group_service.create_group(conn, carol, "另一个组")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO app.group_posts (group_id, author_id, parent_id, content) "
            "VALUES (%s, %s, %s, '跨群回复')",
            (other, carol["id"], main["id"]),
        )

    # 回复不能再被回复（不做二级嵌套）
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO app.group_posts (group_id, author_id, parent_id, content) "
            "VALUES (%s, %s, %s, '二级回复')",
            (group_id, bob["id"], reply["id"]),
        )

    # 非成员直接写群内 AI 消息
    session_id = group_service.create_ai_session(conn, alice, group_id, "越权检查")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO app.group_ai_messages "
            "(session_id, group_id, author_id, sender, content) "
            "VALUES (%s, %s, %s, 'user', '非成员越权提问')",
            (session_id, group_id, admin["id"]),
        )

    # 消息不能写进别的群的会话
    other_session = group_service.create_ai_session(conn, carol, other, "另一个组的会话")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO app.group_ai_messages "
            "(session_id, group_id, author_id, sender, content) "
            "VALUES (%s, %s, %s, 'user', '跨群消息')",
            (other_session, group_id, alice["id"]),
        )


def test_leader_deletes_group_via_http(client, conn, base):
    _login(client)
    alice = _student(base, "alice")
    group_id = group_service.create_group(conn, alice, "待删除的群")

    response = client.post(
        f"/groups/{group_id}/delete",
        data={"csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/groups"
    assert (
        conn.execute(
            "SELECT count(*) AS n FROM app.study_groups WHERE id = %s", (group_id,)
        ).fetchone()["n"]
        == 0
    )


def test_member_cannot_add_or_remove_even_after_leader_transfer(conn, base):
    group_id, alice, bob, carol = _group_with_three(conn, base)
    group_service.transfer_leader(conn, alice, group_id, bob["id"])
    with pytest.raises(PermissionDenied):
        group_service.add_member(conn, carol, group_id, "admin")
    with pytest.raises(PermissionDenied):
        group_service.remove_member(conn, alice, group_id, carol["id"])
    with pytest.raises(ValidationError):
        group_service.remove_member(conn, bob, group_id, bob["id"])
    with pytest.raises(NotFoundError):
        group_service.transfer_leader(conn, bob, group_id, 999999)
