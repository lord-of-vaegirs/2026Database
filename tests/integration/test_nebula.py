from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.db import get_conn
from app.errors import NotFoundError, PermissionDenied
from app.main import app
from app.services import group_service, nebula_service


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
        data={"username": username, "password": "Passw0rd!", "csrf_token": match.group(1)},
        follow_redirects=False,
    )
    assert response.status_code == 303


def _point(conn, course_id: int, name: str) -> int:
    return conn.execute(
        "INSERT INTO app.knowledge_points (course_id, name, origin) "
        "VALUES (%s, %s, 'manual') RETURNING id",
        (course_id, name),
    ).fetchone()["id"]


def _link(conn, conversation_id: int, point_id: int) -> None:
    conn.execute(
        "INSERT INTO app.conversation_knowledge_points (conversation_id, knowledge_point_id) "
        "VALUES (%s, %s)",
        (conversation_id, point_id),
    )


def _conversation(conn, base, title: str, course: str) -> int:
    source_id = conn.execute(
        "SELECT source_id FROM app.conversations WHERE id = %s",
        (base["conversations"]["db-1"],),
    ).fetchone()["source_id"]
    return conn.execute(
        "INSERT INTO app.conversations (source_id, course_id, external_id, title) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (source_id, base["courses"][course], title, title),
    ).fetchone()["id"]


def _tag(conn, owner_id: int, name: str, conversation_id: int) -> int:
    tag_id = conn.execute(
        "INSERT INTO app.tags (owner_id, name) VALUES (%s, %s) RETURNING id",
        (owner_id, name),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO app.conversation_tags (conversation_id, tag_id, created_by) "
        "VALUES (%s, %s, %s)",
        (conversation_id, tag_id, owner_id),
    )
    return tag_id


def _mastery(conn, user_id: int, course_id: int, point_id: int, score: int) -> None:
    conn.execute(
        "INSERT INTO app.knowledge_mastery (user_id, course_id, knowledge_point_id, score) "
        "VALUES (%s, %s, %s, %s)",
        (user_id, course_id, point_id, score),
    )


def _carol(conn) -> dict:
    row = conn.execute(
        "INSERT INTO app.users (username, password_hash, display_name, system_role) "
        "VALUES ('carol', %s, '陈卡', 'student') RETURNING id",
        (hash_password("Passw0rd!"),),
    ).fetchone()
    return {"id": row["id"], "system_role": "student"}


def _edge_pairs(data: dict, mode: str) -> set[frozenset[int]]:
    return {frozenset(edge[:2]) for edge in data["edges"][mode]}


def test_nodes_carry_own_mastery_and_conversation_edges(conn, base):
    alice = _student(base, "alice")
    course_id = base["courses"]["DB"]
    transaction = base["knowledge_point"]
    isolation = _point(conn, course_id, "隔离级别")
    index = _point(conn, course_id, "B+ 树")
    _link(conn, base["conversations"]["db-1"], isolation)
    _mastery(conn, alice["id"], course_id, transaction, 8)
    _mastery(conn, base["users"]["bob"], course_id, isolation, 2)

    data = nebula_service.course_nebula(conn, course_id, alice)

    by_name = {node["name"]: node for node in data["nodes"]}
    assert set(by_name) == {"事务", "隔离级别", "B+ 树"}
    assert by_name["事务"]["score"] == 8
    # 别人的掌握度不出现在自己的星图里
    assert by_name["隔离级别"]["score"] is None
    assert by_name["B+ 树"]["conversations"] == []
    assert by_name["事务"]["primary_tag"] == base["tag"]
    # 「事务」和「隔离级别」关联到同一段会话，「B+ 树」孤立
    assert _edge_pairs(data, "conversation") == {frozenset({transaction, isolation})}
    assert index not in {n for pair in _edge_pairs(data, "conversation") for n in pair}
    assert data["summary"] == {"count": 3, "assessed": 1, "average": 8.0, "weak": 0}


def test_tag_and_prereq_edges(conn, base):
    alice = _student(base, "alice")
    course_id = base["courses"]["DB"]
    owner = base["users"]["alice"]
    transaction = base["knowledge_point"]

    lock_conv = _conversation(conn, base, "两阶段锁", "DB")
    lock = _point(conn, course_id, "两阶段锁")
    _link(conn, lock_conv, lock)
    # 两段会话都打上「事务」标签 → 共用标签连线
    conn.execute(
        "INSERT INTO app.conversation_tags (conversation_id, tag_id, created_by) "
        "VALUES (%s, %s, %s)",
        (lock_conv, base["tag"], owner),
    )

    sql_conv = _conversation(conn, base, "SQL 基础", "DB")
    select_point = _point(conn, course_id, "SELECT")
    _link(conn, sql_conv, select_point)
    sql_tag = _tag(conn, owner, "SQL", sql_conv)
    # 先修图：SQL → 事务
    conn.execute(
        "INSERT INTO app.tag_edges (from_tag_id, to_tag_id) VALUES (%s, %s)",
        (sql_tag, base["tag"]),
    )

    data = nebula_service.course_nebula(conn, course_id, alice)

    assert _edge_pairs(data, "conversation") == set()
    assert _edge_pairs(data, "tag") == {frozenset({transaction, lock})}
    assert _edge_pairs(data, "prereq") == {
        frozenset({select_point, transaction}),
        frozenset({select_point, lock}),
    }
    assert {tag["name"] for tag in data["tags"]} == {"事务", "SQL"}


def test_requires_course_access(conn, base):
    carol = _carol(conn)
    with pytest.raises(PermissionDenied):
        nebula_service.course_nebula(conn, base["courses"]["DB"], carol)
    with pytest.raises(NotFoundError):
        nebula_service.course_nebula(conn, 999999, _student(base, "alice"))
    assert nebula_service.readable_courses(conn, carol["id"]) == []


def test_group_shared_reader_sees_points_but_not_others_mastery(conn, base):
    alice = _student(base, "alice")
    carol = _carol(conn)
    course_id = base["courses"]["DB"]
    _mastery(conn, alice["id"], course_id, base["knowledge_point"], 9)

    group_id = group_service.create_group(conn, alice, "星云组")
    group_service.add_member(conn, alice, group_id, "carol")
    group_service.share_course(conn, alice, group_id, course_id)

    data = nebula_service.course_nebula(conn, course_id, carol)
    assert data["role"] is None
    assert [node["score"] for node in data["nodes"]] == [None]
    assert [c["id"] for c in data["nodes"][0]["conversations"]] == [base["conversations"]["db-1"]]
    assert [c["id"] for c in nebula_service.readable_courses(conn, carol["id"])] == [course_id]


def test_pages_and_entry_points(client, conn, base):
    course_id = base["courses"]["DB"]
    _login(client)

    detail = client.get(f"/courses/{course_id}")
    assert f'href="/courses/{course_id}/nebula"' in detail.text
    assert 'href="/nebula"' in detail.text

    page = client.get(f"/courses/{course_id}/nebula")
    assert page.status_code == 200
    match = re.search(
        r'<script type="application/json" id="nebula-data">(.*?)</script>', page.text, re.S
    )
    assert match
    payload = json.loads(match.group(1))
    assert payload["course"]["id"] == course_id
    assert [node["name"] for node in payload["nodes"]] == ["事务"]
    assert 'action="/tutor/session"' in page.text
    assert "/static/nebula.js" in page.text

    # alice 有两门课：入口页让她挑
    index = client.get("/nebula")
    assert index.status_code == 200
    assert f"/courses/{course_id}/nebula" in index.text
    assert f"/courses/{base['courses']['OS']}/nebula" in index.text

    api = client.get(f"/api/courses/{course_id}/nebula")
    assert api.status_code == 200
    assert api.json()["summary"]["count"] == 1


def test_empty_course_and_forbidden_course(client, conn, base):
    _login(client)
    empty = client.get(f"/courses/{base['courses']['OS']}/nebula")
    assert empty.status_code == 200
    assert "这门课还没有知识点" in empty.text
    assert "nebula-data" not in empty.text

    _carol(conn)
    other = TestClient(app)
    _login(other, "carol")
    assert other.get(f"/courses/{base['courses']['DB']}/nebula").status_code == 403
    assert other.get(f"/api/courses/{base['courses']['DB']}/nebula").status_code == 403
