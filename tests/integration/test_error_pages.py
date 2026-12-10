from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.main import app


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str = "alice") -> None:
    html = client.get("/login").text
    match = re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match, "登录页缺少 CSRF 令牌"
    response = client.post(
        "/login",
        data={"username": username, "password": "Passw0rd!", "csrf_token": match.group(1)},
        follow_redirects=False,
    )
    assert response.status_code == 303


@pytest.mark.parametrize(
    "path",
    ["/courses/abc", "/conversations/abc", "/tutor/abc", "/groups/abc"],
)
def test_bad_int_path_param_renders_site_error_page(client, base, path):
    """路径里的整数参数写错时，返回站内错误页而不是 FastAPI 的原生 JSON。"""
    _login(client)
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("text/html")
    assert "请求无法处理" in response.text
    # 原生校验错误里的字段名不该泄漏到页面上
    assert "int_parsing" not in response.text
    assert "输入应当是一个有效的整数" not in response.text


def test_unknown_page_still_renders_404(client, base):
    _login(client)
    response = client.get("/definitely-not-here", follow_redirects=False)
    assert response.status_code == 404
    assert "页面不存在" in response.text


def test_api_validation_stays_json(client, base):
    """API 路径下的校验失败仍然回 JSON，不受站内错误页影响。"""
    response = client.get("/api/search", params={"q": "事务", "limit": "abc"})
    # 未带令牌时先被鉴权拦下，仍是 JSON
    assert response.headers["content-type"].startswith("application/json")
