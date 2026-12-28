"""严格解析 JSON 并验证字符串可编码为 UTF-8。"""

from __future__ import annotations

import json
from typing import Any


def strict_json_loads(text: str) -> Any:
    def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"JSON 对象键重复: {key!r}")
            out[key] = value
        return out

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"JSON 禁止常量 {token}")

    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 格式错误: {exc.msg}（第 {exc.lineno} 行）") from exc
    except RecursionError as exc:
        raise ValueError("JSON 嵌套层级过深") from exc

    pending = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("JSON 字符串或对象键包含未配对的 Unicode 代理码位") from exc
        elif isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return data
