"""用户输入的直接净化工具：文本进 SQL 之前先在这里收拾干净。

只做与数据库无关的纯文本处理，不引入任何依赖，服务和路由层都可以放心引用。
"""

from __future__ import annotations

# C0 控制字符（0x00–0x1F）与 DEL（0x7F）。PostgreSQL 的 text 不接受 NUL（0x00），
# 其余控制字符留在检索词里也没有意义，统一换成空格再折叠连续空白。
_CONTROL_CHARS = "".join(chr(code) for code in (*range(0x20), 0x7F))
_CONTROL_TRANSLATION = {ord(char): " " for char in _CONTROL_CHARS}


def clean_query(value: str | None, limit: int = 100) -> str:
    """净化用户输入的检索词：控制字符换成空格、折叠连续空白、截断、去首尾空白。

    返回的字符串可以安全地拼进 ILIKE 参数，不会触发
    ``psycopg.DataError: PostgreSQL text fields cannot contain NUL (0x00) bytes``。
    """
    if not value:
        return ""
    text = value.translate(_CONTROL_TRANSLATION)
    text = " ".join(text.split())
    if limit > 0:
        text = text[:limit]
    return text.strip()
