"""知识星云：把一门课的知识点画成星图。

每个知识点是一颗星，亮度取本人的测验掌握度（1–10，未评估为 None）。
星与星之间的连线有三种依据，前端可切换：

- conversation：两个知识点关联到同一段（本人可读的）会话；
- tag：两个知识点所在会话共用同一个标签；
- prereq：两个知识点的标签在知识先修图里有一条先修边。

可见性沿用现有规则：课程要可读（成员或群组共享），会话只统计
``app.can_read_conversation`` 放行的那些，所以看不到别人私有会话
带出来的关联和标签。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations

from ..errors import NotFoundError, PermissionDenied
from ..permissions import can_read_course, get_course_role

EDGE_MODES = ("conversation", "tag", "prereq")
# 单一模式下最多返回的连线数；同一标签下的知识点两两相连时数量是平方级的。
MAX_EDGES = 3000
WEAK_SCORE = 5


def course_nebula(conn, course_id: int, user: dict) -> dict:
    user_id = user["id"]
    course = conn.execute(
        "SELECT id, code, name, semester FROM app.courses WHERE id = %s", (course_id,)
    ).fetchone()
    if course is None:
        raise NotFoundError("课程不存在")
    role = get_course_role(conn, course_id, user_id)
    if role is None and not can_read_course(conn, course_id, user_id):
        raise PermissionDenied("你没有该课程的访问权限")

    points = conn.execute(
        """
        SELECT kp.id, kp.name, kp.description, kp.origin,
               km.score, km.sample_count
          FROM app.knowledge_points kp
          LEFT JOIN app.knowledge_mastery km
                 ON km.knowledge_point_id = kp.id
                AND km.user_id = %(uid)s
                AND km.course_id = %(course_id)s
         WHERE kp.course_id = %(course_id)s
         ORDER BY kp.name
        """,
        {"uid": user_id, "course_id": course_id},
    ).fetchall()

    links = conn.execute(
        """
        SELECT ckp.knowledge_point_id, v.id AS conversation_id, v.title
          FROM app.conversation_knowledge_points ckp
          JOIN app.knowledge_points kp ON kp.id = ckp.knowledge_point_id
          JOIN app.conversations v ON v.id = ckp.conversation_id
         WHERE kp.course_id = %(course_id)s
           AND app.can_read_conversation(v.id, %(uid)s)
         ORDER BY v.started_at DESC NULLS LAST, v.id DESC
        """,
        {"uid": user_id, "course_id": course_id},
    ).fetchall()

    conversation_ids = sorted({row["conversation_id"] for row in links})
    conv_tags: dict[int, list[int]] = defaultdict(list)
    tags: dict[int, dict] = {}
    if conversation_ids:
        for row in conn.execute(
            """
            SELECT ct.conversation_id, t.id, t.name, t.color
              FROM app.conversation_tags ct
              JOIN app.tags t ON t.id = ct.tag_id
             WHERE ct.conversation_id = ANY(%s)
             ORDER BY t.name
            """,
            (conversation_ids,),
        ).fetchall():
            conv_tags[row["conversation_id"]].append(row["id"])
            tags[row["id"]] = {"id": row["id"], "name": row["name"], "color": row["color"]}

    prereq_pairs: list[tuple[int, int]] = []
    if tags:
        prereq_pairs = [
            (row["from_tag_id"], row["to_tag_id"])
            for row in conn.execute(
                """
                SELECT from_tag_id, to_tag_id
                  FROM app.tag_edges
                 WHERE from_tag_id = ANY(%(ids)s) AND to_tag_id = ANY(%(ids)s)
                """,
                {"ids": list(tags)},
            ).fetchall()
        ]

    point_convs: dict[int, list[dict]] = defaultdict(list)
    for row in links:
        point_convs[row["knowledge_point_id"]].append(
            {"id": row["conversation_id"], "title": row["title"]}
        )

    nodes = []
    for point in points:
        convs = point_convs.get(point["id"], [])
        tag_counter: Counter[int] = Counter()
        for conv in convs:
            tag_counter.update(conv_tags.get(conv["id"], []))
        ranked = [tag_id for tag_id, _ in sorted(
            tag_counter.items(), key=lambda item: (-item[1], tags[item[0]]["name"])
        )]
        nodes.append(
            {
                "id": point["id"],
                "name": point["name"],
                "description": point["description"],
                "origin": point["origin"],
                "score": point["score"],
                "sample_count": point["sample_count"] or 0,
                "conversations": convs,
                "tags": ranked,
                "primary_tag": ranked[0] if ranked else None,
            }
        )

    scored = [node["score"] for node in nodes if node["score"] is not None]
    return {
        "course": dict(course),
        "role": role,
        "nodes": nodes,
        "tags": sorted(tags.values(), key=lambda tag: tag["name"]),
        "edges": {
            "conversation": _shared_edges(nodes, lambda n: [c["id"] for c in n["conversations"]]),
            "tag": _shared_edges(nodes, lambda n: n["tags"]),
            "prereq": _prereq_edges(nodes, prereq_pairs),
        },
        "summary": {
            "count": len(nodes),
            "assessed": len(scored),
            "average": round(sum(scored) / len(scored), 1) if scored else None,
            "weak": sum(1 for score in scored if score < WEAK_SCORE),
        },
    }


def readable_courses(conn, user_id: int) -> list[dict]:
    """星云入口的课程列表：本人是成员的课程，加上群组共享给他的课程。"""
    return conn.execute(
        """
        SELECT c.id, c.code, c.name, c.semester, cm.role,
               (SELECT count(*) FROM app.knowledge_points kp
                 WHERE kp.course_id = c.id) AS point_count
          FROM app.courses c
          LEFT JOIN app.course_members cm
                 ON cm.course_id = c.id AND cm.user_id = %(uid)s
         WHERE cm.user_id IS NOT NULL OR app.can_read_course(c.id, %(uid)s)
         ORDER BY c.created_at DESC, c.id DESC
        """,
        {"uid": user_id},
    ).fetchall()


def _shared_edges(nodes: list[dict], keys) -> list[list[int]]:
    """两个知识点共享的键越多，连线权重越大。返回 [a, b, 权重]，a < b。"""
    by_key: dict[int, list[int]] = defaultdict(list)
    for node in nodes:
        for key in set(keys(node)):
            by_key[key].append(node["id"])
    weights: Counter[tuple[int, int]] = Counter()
    for members in by_key.values():
        for a, b in combinations(sorted(members), 2):
            weights[(a, b)] += 1
    return _top(weights)


def _prereq_edges(nodes: list[dict], pairs: list[tuple[int, int]]) -> list[list[int]]:
    """标签 a→b 有先修边时，带 a 的知识点和带 b 的知识点相连。"""
    if not pairs:
        return []
    by_tag: dict[int, set[int]] = defaultdict(set)
    for node in nodes:
        for tag_id in node["tags"]:
            by_tag[tag_id].add(node["id"])
    weights: Counter[tuple[int, int]] = Counter()
    for from_tag, to_tag in pairs:
        for a in by_tag.get(from_tag, ()):
            for b in by_tag.get(to_tag, ()):
                if a != b:
                    weights[(min(a, b), max(a, b))] += 1
    return _top(weights)


def _top(weights: Counter[tuple[int, int]]) -> list[list[int]]:
    ranked = sorted(weights.items(), key=lambda item: (-item[1], item[0]))[:MAX_EDGES]
    return [[a, b, weight] for (a, b), weight in ranked]
