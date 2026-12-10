from __future__ import annotations

from app.text import clean_query


def test_nul_and_control_chars_become_spaces():
    assert clean_query("\x00") == ""
    assert clean_query("a\x00b") == "a b"
    assert clean_query("a\x00\x00b") == "a b"
    # 其它控制字符同样处理，不留给 Postgres
    assert clean_query("a\nb\tc\x1bd\x7fe") == "a b c d e"


def test_collapses_whitespace_and_trims():
    assert clean_query("  事务  ") == "事务"
    assert clean_query("事务\x00  隔离") == "事务 隔离"
    assert clean_query("\x00  \x00") == ""


def test_truncates_to_limit():
    assert clean_query("x" * 200) == "x" * 100
    assert clean_query("x" * 200, limit=50) == "x" * 50
    assert clean_query("x" * 200, limit=0) == "x" * 200


def test_handles_none_and_empty():
    assert clean_query(None) == ""
    assert clean_query("") == ""
