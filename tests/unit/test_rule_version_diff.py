"""版本差异是配置值差异，保留类型、数组顺序和提示词空白。"""

from __future__ import annotations

import pytest

from app.core.rule_version_diff import compare_configs


def _change(before, after, field):
    changes = compare_configs(before, after)
    assert len(changes) == 1
    assert changes[0]["field"] == field
    return changes[0]


def test_equal_nested_objects_ignore_dictionary_key_order():
    before = {"output_schema": {"type": "object", "properties": {"x": {"type": "string", "title": "名称"}}}}
    after = {"output_schema": {"properties": {"x": {"title": "名称", "type": "string"}}, "type": "object"}}
    assert compare_configs(before, after) == []


@pytest.mark.parametrize("before,after", [(True, 1), (False, 0), ([True], [1]), ({"x": False}, {"x": 0})])
def test_boolean_and_number_are_distinct_json_values(before, after):
    assert _change({"output_schema": before}, {"output_schema": after}, "output_schema")["kind"] == "changed"


def test_field_order_and_schema_array_order_are_significant():
    change = _change({"field_defs": ["left", "right"]}, {"field_defs": ["right", "left"]}, "field_defs")
    assert change["before"] == ["left", "right"]
    assert change["after"] == ["right", "left"]
    assert compare_configs({"output_schema": {"required": ["a", "b"]}}, {"output_schema": {"required": ["b", "a"]}})


@pytest.mark.parametrize("field", ["system_prompt", "prompt_template"])
def test_prompts_have_line_diff_and_preserve_newlines_and_trailing_spaces(field):
    before = "共同第一行\n旧行 \n"
    after = "共同第一行\n新行\n"
    change = _change({field: before}, {field: after}, field)
    assert change["before"] == before and change["after"] == after
    lines = change["lines"]
    assert all(set(line) == {"kind", "text"} for line in lines)
    assert any(line["text"] == "旧行 \n" for line in lines)
    assert any(line["text"] == "新行\n" for line in lines)
    assert compare_configs({field: "内容"}, {field: "内容\n"})


def test_missing_value_is_distinct_from_explicit_null():
    added = _change({}, {"output_schema": None}, "output_schema")
    assert added["kind"] == "added"
    assert "before" not in added and added["after"] is None
    removed = _change({"output_schema": None}, {}, "output_schema")
    assert removed["kind"] == "removed"
    assert removed["before"] is None and "after" not in removed


def test_schema_diff_has_json_pointer_paths_and_preserves_nulls():
    before = {"output_schema": {"properties": {"a/b~c": {"title": None, "type": "string"}, "old": {"type": "number"}}}}
    after = {"output_schema": {"properties": {"a/b~c": {"title": "新标题", "type": "string"}, "new": None}}}
    change = _change(before, after, "output_schema")
    children = {item["path"]: item for item in change["children"]}
    title = children["/properties/a~1b~0c/title"]
    assert title["kind"] == "changed" and title["before"] is None
    assert title["after"] == "新标题"
    assert children["/properties/old"]["kind"] == "removed"
    assert "after" not in children["/properties/old"]
    assert children["/properties/new"]["kind"] == "added"
    assert "before" not in children["/properties/new"]
    assert children["/properties/new"]["after"] is None


def test_schema_root_type_change_uses_empty_json_pointer():
    change = _change({"output_schema": None}, {"output_schema": {"type": "object"}}, "output_schema")
    root = next(child for child in change["children"] if child["path"] == "")
    assert root["before"] is None and root["after"] == {"type": "object"}
