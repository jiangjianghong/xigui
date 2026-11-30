"""配置版本的确定性差异。只比较配置，不调用模型或比较版本名称。"""

from __future__ import annotations

import json
from difflib import SequenceMatcher
from typing import Any

_PROMPT_FIELDS = {"system_prompt", "prompt_template"}
_MISSING = object()


def _equal(before: Any, after: Any) -> bool:
    # Python 的 True == 1；JSON 中它们的语义不同，不能误判为无变化。
    return json.dumps(before, sort_keys=True, ensure_ascii=False) == json.dumps(
        after, sort_keys=True, ensure_ascii=False
    )


def _entry(before: Any, after: Any) -> dict[str, Any]:
    kind = "added" if before is _MISSING else "removed" if after is _MISSING else "changed"
    out: dict[str, Any] = {"kind": kind}
    if before is not _MISSING:
        out["before"] = before
    if after is not _MISSING:
        out["after"] = after
    return out


def _pointer(path: str, key: str | int) -> str:
    return path + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _json_changes(before: Any, after: Any, path: str = "") -> list[dict[str, Any]]:
    if before is not _MISSING and after is not _MISSING and _equal(before, after):
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [
            change
            for key in sorted(before.keys() | after.keys())
            for change in _json_changes(
                before.get(key, _MISSING), after.get(key, _MISSING), _pointer(path, key)
            )
        ]
    if isinstance(before, list) and isinstance(after, list):
        return [
            change
            for index in range(max(len(before), len(after)))
            for change in _json_changes(
                before[index] if index < len(before) else _MISSING,
                after[index] if index < len(after) else _MISSING,
                _pointer(path, index),
            )
        ]
    return [{"path": path, **_entry(before, after)}]


def _line_changes(before: str, after: str) -> list[dict[str, str]]:
    a, b = before.splitlines(keepends=True), after.splitlines(keepends=True)
    lines: list[dict[str, str]] = []
    for operation, a0, a1, b0, b1 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if operation == "equal":
            lines.extend({"kind": "equal", "text": line} for line in a[a0:a1])
        else:
            lines.extend({"kind": "removed", "text": line} for line in a[a0:a1])
            lines.extend({"kind": "added", "text": line} for line in b[b0:b1])
    return lines


def compare_configs(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """逐字段增删改；提示词附行差异，JSON 值附 JSON Pointer 层级差异。"""
    changes = []
    for field in dict.fromkeys([*before, *after]):
        a, b = before.get(field, _MISSING), after.get(field, _MISSING)
        if a is not _MISSING and b is not _MISSING and _equal(a, b):
            continue
        change = {"field": field, **_entry(a, b)}
        if field in _PROMPT_FIELDS:
            change["lines"] = _line_changes(
                a if isinstance(a, str) else "", b if isinstance(b, str) else ""
            )
        elif isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
            change["children"] = _json_changes(a, b)
        changes.append(change)
    return changes
