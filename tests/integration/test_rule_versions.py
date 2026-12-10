"""规则版本 HTTP 契约；仅使用 conftest 的隔离 SQLite 和本地 LLM stub。"""

from __future__ import annotations

from copy import deepcopy

import pytest
import yaml
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import attributes

from app.db import repo_history, repo_rules
from app.rules import llm_rule


CONFIG = {
    "name": "原始规则",
    "description": "版本测试",
    "rule_type": "judge",
    "field_defs": ["left", "right"],
    "require_field_name": False,
    "system_prompt": "系统 V1",
    "prompt_template": "V1: {left} / {right}",
    "output_schema": None,
}
RESERVED = ["rule_id", "rule_name", "rule_version", "version_name", "rule_type", "result", "reason", "time", "cost"]


def _payload(**changes):
    return {"id": "RV", **deepcopy(CONFIG), **changes}


def _create(client, **changes):
    response = client.post("/admin/rules", json=_payload(**changes))
    assert response.status_code == 201, response.text
    return response.json()


def _put(client, rule_id="RV", *, headers=None, **changes):
    return client.put(
        f"/admin/rules/{rule_id}",
        json=_payload(**changes),
        headers=headers or {},
    )


def _get(client, rule_id="RV"):
    response = client.get(f"/admin/rules/{rule_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _versions(client, rule_id="RV"):
    response = client.get(f"/admin/rules/{rule_id}/versions")
    assert response.status_code == 200, response.text
    return response.json()


def _version(client, number, rule_id="RV"):
    response = client.get(f"/admin/rules/{rule_id}/versions/{number}")
    assert response.status_code == 200, response.text
    return response.json()


def _compare(client, query_version=None, **fields):
    query = "" if query_version is None else f"?version={query_version}"
    payload = fields or {"left": {"value": "甲"}, "right": {"value": "乙"}}
    return client.post(f"/compare{query}", json={"rule_id": "RV", **payload})


def _upload(client, rules):
    content = yaml.safe_dump({"rules": rules}, allow_unicode=True)
    return client.post(
        "/admin/import",
        files={"file": ("versions.yaml", content.encode(), "application/x-yaml")},
    )


def _latest_history(client):
    item = client.get("/admin/history").json()["items"][0]
    response = client.get(f"/admin/history/{item['id']}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def stub_llm(monkeypatch):
    state = {
        "content": '{"match":true,"reason":"ok"}',
        "calls": [],
        "during_call": None,
    }

    def _fake(messages, **kwargs):
        state["calls"].append(deepcopy(messages))
        if state["during_call"] is not None:
            state["during_call"]()
        return state["content"], {"total_tokens": 4}

    monkeypatch.setattr(llm_rule, "chat_json", _fake)
    return state


def test_create_starts_v1_and_retains_legacy_rule_shape(client):
    created = _create(client, version_name="初始版")
    assert created["rule_id"] == "RV"
    assert created["rules_loaded"] == 1
    rule = _get(client)
    assert {key: rule.get(key) for key in CONFIG} == CONFIG
    assert rule["project"] is None
    assert rule["latest_version"] == 1
    assert rule["default_version"] is None
    assert rule["version_name"] == "初始版"
    assert rule["version_count"] == 1
    assert isinstance(rule["revision"], str) and rule["revision"]
    versions = _versions(client)
    assert versions["rule_id"] == "RV"
    assert versions["revision"] == rule["revision"]
    assert versions["latest_version"] == 1
    assert versions["default_version"] is None
    assert len(versions["versions"]) == 1
    entry = versions["versions"][0]
    assert entry["version"] == 1 and entry["name"] == "初始版"
    assert entry["created_at"] and entry["updated_at"]
    detail = _version(client, 1)
    assert detail["config"] == CONFIG
    assert "id" not in detail["config"] and "project" not in detail["config"]


def test_legacy_put_appends_and_unchanged_put_does_not_create_version(client):
    _create(client, version_name="基础")
    before = _get(client)
    unchanged = _put(client)
    assert unchanged.status_code == 200
    assert unchanged.json()["changed"] is False
    assert unchanged.json()["rule_version"] == 1
    assert _get(client)["revision"] == before["revision"]
    changed = _put(client, prompt_template="V2: {left} / {right}")
    assert changed.status_code == 200
    assert changed.json()["changed"] is True
    assert changed.json()["rule_version"] == 2
    assert changed.json()["revision"] != before["revision"]
    assert _get(client)["version_name"] == "基础"
    assert _version(client, 1)["config"] == CONFIG


@pytest.mark.parametrize("operation", ["save", "import"])
def test_noop_counts_use_locked_revision_when_initial_row_is_stale(client, monkeypatch, operation):
    _create(client)
    assert _put(client, description="V2").status_code == 200
    original_get = repo_rules.get_by_rule_id
    stale_once = True

    def stale_read(db, rule_id):
        nonlocal stale_once
        row = original_get(db, rule_id)
        if row is not None and stale_once:
            stale_once = False
            # Simulate the initial nonlocking read predating a concurrent save.
            # The locked refresh must observe the actual persisted revision.
            attributes.set_committed_value(row, "revision", row.revision - 1)
        return row

    monkeypatch.setattr(repo_rules, "get_by_rule_id", stale_read)
    if operation == "save":
        response = _put(client, description="V2")
        assert response.status_code == 200, response.text
        assert response.json()["changed"] is False
    else:
        response = _upload(client, [_payload(description="V2")])
        assert response.status_code == 200, response.text
        assert response.json()["rules"] == {"created": 0, "updated": 0, "skipped": 1}
    assert _get(client)["latest_version"] == 2


def test_version_name_change_in_put_appends_but_patch_name_does_not(client):
    _create(client, version_name="最初")
    assert _put(client, version_name="候选").json()["rule_version"] == 2
    before = _get(client)
    response = client.patch("/admin/rules/RV/versions/1/name", json={"name": "已验证"})
    assert response.status_code == 200
    assert _get(client)["latest_version"] == 2
    assert _get(client)["version_count"] == 2
    assert _get(client)["revision"] != before["revision"]
    assert _version(client, 1)["name"] == "已验证"
    assert _get(client)["version_name"] == "候选"


def test_overwrite_old_version_preserves_latest_and_uses_target_for_noop(client):
    _create(client, version_name="旧版")
    assert _put(client, name="新版规则", prompt_template="V2 {left} {right}", version_name="新版").status_code == 200
    overwritten = _put(client, version=1, description="修复旧版")
    assert overwritten.status_code == 200
    assert overwritten.json()["rule_version"] == 1
    assert overwritten.json()["changed"] is True
    assert _get(client)["latest_version"] == 2
    assert _get(client)["name"] == "新版规则"
    assert _version(client, 1)["name"] == "旧版"
    repeat = _put(client, version=1, description="修复旧版")
    assert repeat.status_code == 200 and repeat.json()["changed"] is False
    assert _get(client)["version_count"] == 2


def test_overwrite_latest_updates_legacy_latest_fields(client):
    _create(client)
    assert _put(client, prompt_template="V2 {left} {right}").status_code == 200
    response = _put(client, version=2, name="覆盖后的名称")
    assert response.status_code == 200
    assert response.json()["rule_version"] == 2
    assert _get(client)["name"] == "覆盖后的名称"
    assert _get(client)["version_count"] == 2


def test_renaming_business_id_preserves_version_chain(client, db):
    _create(client)
    internal_id = repo_rules.get_by_rule_id(db, "RV").id
    assert _put(client, prompt_template="V2 {left} {right}").status_code == 200
    response = _put(client, id="RENAMED", prompt_template="V2 {left} {right}")
    assert response.status_code == 200
    assert response.json()["changed"] is True
    assert client.get("/admin/rules/RV").status_code == 404
    assert repo_rules.get_by_rule_id(db, "RENAMED").id == internal_id
    assert _get(client, "RENAMED")["latest_version"] == 2
    assert _version(client, 1, "RENAMED")["config"] == CONFIG


def test_setting_default_does_not_change_latest_or_create_version(client):
    _create(client)
    assert _put(client, name="V2 名称").status_code == 200
    pinned = client.put("/admin/rules/RV/default-version", json={"version": 1})
    assert pinned.status_code == 200
    assert _get(client)["default_version"] == 1
    assert _get(client)["latest_version"] == 2
    assert _get(client)["name"] == "V2 名称"
    assert client.put("/admin/rules/RV/default-version", json={"version": None}).status_code == 200
    assert _get(client)["default_version"] is None
    assert _get(client)["version_count"] == 2


def test_latest_and_pinned_versions_cannot_be_deleted_and_numbers_are_not_reused(client):
    _create(client)
    assert _put(client, description="V2").status_code == 200
    assert _put(client, description="V3").status_code == 200
    assert client.put("/admin/rules/RV/default-version", json={"version": 1}).status_code == 200
    for number in (1, 3):
        assert client.delete(f"/admin/rules/RV/versions/{number}").status_code == 409
    assert client.delete("/admin/rules/RV/versions/2").status_code == 200
    assert client.get("/admin/rules/RV/versions/2").status_code == 404
    response = _put(client, description="V4")
    assert response.status_code == 200 and response.json()["rule_version"] == 4
    assert {v["version"] for v in _versions(client)["versions"]} == {1, 3, 4}


@pytest.mark.parametrize("operation", ["append", "overwrite", "default", "name", "delete", "rule_delete"])
def test_stale_revision_returns_409_without_mutation(client, operation):
    _create(client)
    stale = _get(client)["revision"]
    assert _put(client, description="V2").status_code == 200
    before = _versions(client)
    headers = {"X-Rule-Revision": stale}
    if operation == "append":
        response = _put(client, headers=headers, description="stale append")
    elif operation == "overwrite":
        response = _put(client, headers=headers, version=1, description="stale overwrite")
    elif operation == "default":
        response = client.put("/admin/rules/RV/default-version", json={"version": 1}, headers=headers)
    elif operation == "name":
        response = client.patch("/admin/rules/RV/versions/1/name", json={"name": "stale"}, headers=headers)
    elif operation == "delete":
        response = client.delete("/admin/rules/RV/versions/1", headers=headers)
    else:
        response = client.delete("/admin/rules/RV", headers=headers)
    assert response.status_code == 409, response.text
    assert _versions(client) == before
    assert _version(client, 1)["config"] == CONFIG


def test_fresh_revision_is_accepted_and_legacy_write_can_omit_it(client):
    _create(client)
    headers = {"X-Rule-Revision": _get(client)["revision"]}
    assert _put(client, headers=headers, description="fresh").status_code == 200
    assert _put(client, description="legacy").status_code == 200
    assert _get(client)["latest_version"] == 3


def test_compare_explicit_version_overrides_pin_then_latest_and_remains_flat(client, stub_llm):
    _create(client)
    assert _put(client, prompt_template="V2: {left} / {right}").status_code == 200
    latest = _compare(client)
    assert latest.status_code == 200 and latest.json()["rule_version"] == 2
    assert client.put("/admin/rules/RV/default-version", json={"version": 1}).status_code == 200
    assert _compare(client).json()["rule_version"] == 1
    explicit = _compare(client, 2)
    assert explicit.status_code == 200 and explicit.json()["rule_version"] == 2
    body = explicit.json()
    assert body["left"] == {"value": "甲"}
    assert body["right"] == {"value": "乙"}
    assert "fields" not in body and "project" not in body
    assert type(body["rule_version"]) is int
    assert "V1:" in stub_llm["calls"][1][-1]["content"]
    assert "V2:" in stub_llm["calls"][2][-1]["content"]


@pytest.mark.parametrize("version", [0, -1, "invalid", "1.5", ""])
def test_invalid_compare_version_is_422_without_llm(client, stub_llm, version):
    _create(client)
    assert _compare(client, version).status_code == 422
    assert stub_llm["calls"] == []


def test_missing_version_is_404_without_llm(client, stub_llm):
    _create(client)
    assert _compare(client, 2).status_code == 404
    assert stub_llm["calls"] == []


@pytest.mark.parametrize("version", ["1.0", "true", 2147483648])
def test_compare_version_rejects_noncanonical_or_out_of_range_integer(client, stub_llm, version):
    _create(client)
    assert _compare(client, version).status_code == 422
    assert stub_llm["calls"] == []


def test_compare_validates_field_keys_and_required_names_against_selected_version(client, stub_llm):
    _create(client)
    assert _put(client, field_defs=["new"], require_field_name=True, prompt_template="V2 {new}").status_code == 200
    assert _compare(client).status_code == 422
    assert _compare(client, 1).status_code == 200
    assert _compare(client, 2, new={"value": "甲"}).status_code == 422
    assert _compare(client, 2, new={"name": "名称", "value": "甲"}).status_code == 200
    assert len(stub_llm["calls"]) == 2


def test_compare_uses_selected_rule_type_and_output_schema(client, stub_llm):
    _create(client)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
    assert _put(client, rule_type="custom", output_schema=schema).status_code == 200
    assert _compare(client, 1).json()["rule_type"] == "judge"
    stub_llm["content"] = '{"reason":"ok","value":{"ok":true}}'
    custom = _compare(client, 2)
    assert custom.status_code == 200
    assert custom.json()["rule_type"] == "custom"
    assert custom.json()["result"] == {"ok": True}
    stub_llm["content"] = '{"reason":"bad","value":{"ok":"yes"}}'
    assert _compare(client, 2).status_code == 502


def test_body_version_is_an_ordinary_dynamic_field(client, stub_llm):
    _create(client, field_defs=["version"], prompt_template="{version}")
    response = _compare(client, 1, version={"value": "业务版本"})
    assert response.status_code == 200
    assert response.json()["rule_version"] == 1
    assert response.json()["version"] == {"value": "业务版本"}


def test_full_save_can_clear_custom_field_definitions_and_append_default_keys(client, stub_llm):
    _create(client)
    payload = _payload(prompt_template="默认 {field_a} {field_b}")
    payload.pop("field_defs")
    response = client.put("/admin/rules/RV", json=payload)
    assert response.status_code == 200
    assert response.json()["rule_version"] == 2
    assert _version(client, 2)["config"]["field_defs"] is None
    assert _compare(client, 2, field_a={"value": "甲"}, field_b={"value": "乙"}).status_code == 200
    assert _compare(client, 1).status_code == 200


def test_history_freezes_config_name_and_requested_version_before_llm(client, stub_llm):
    _create(client, version_name="调用时名称")
    assert client.post("/admin/projects", json={"key": "snap", "name": "调用时项目"}).status_code == 201
    assert _put(client, project="snap").status_code == 200

    def _mutate():
        assert _put(client, id="AFTER", name="调用后规则", project=None, version=1, version_name="调用后版本").status_code == 200
        assert client.delete("/admin/projects/snap").status_code == 200

    stub_llm["during_call"] = _mutate
    response = _compare(client, 1)
    assert response.status_code == 200
    body = response.json()
    assert body["rule_id"] == "RV"
    assert body["rule_name"] == CONFIG["name"]
    assert body["rule_version"] == 1
    assert body["version_name"] == "调用时名称"
    item = _latest_history(client)
    assert item["rule_id"] == "RV"
    assert item["rule_name"] == CONFIG["name"]
    assert item["rule_version"] == 1
    assert item["version_name"] == "调用时名称"
    assert item["requested_version"] == 1
    assert item["rule_config_snapshot"] == {"id": "RV", **CONFIG}
    assert item["project_key"] == "snap" and item["project_name"] == "调用时项目"
    assert "version" not in item["raw_request"]


def test_automatic_selection_records_no_requested_version_and_history_survives_delete(client, stub_llm):
    _create(client)
    assert _compare(client).status_code == 200
    assert _put(client, description="V2").status_code == 200
    assert client.delete("/admin/rules/RV/versions/1").status_code == 200
    item = _latest_history(client)
    assert item["requested_version"] is None
    assert item["rule_version"] == 1
    assert item["rule_config_snapshot"] == {"id": "RV", **CONFIG}


def test_legacy_history_keeps_unknown_version_and_snapshot_null(client, db):
    repo_history.add(db, {"rule_id": "LEGACY", "fields": [], "result": True, "time_ms": 1})
    db.commit()
    item = _latest_history(client)
    assert item["rule_version"] is None
    assert item["version_name"] is None
    assert item["requested_version"] is None
    assert item["rule_config_snapshot"] is None


def test_history_failure_still_returns_success_and_actual_version(client, stub_llm, monkeypatch):
    _create(client)

    def _fail(*args, **kwargs):
        raise OperationalError("INSERT", {}, Exception("isolated failure"))

    monkeypatch.setattr(repo_history, "add", _fail)
    response = _compare(client, 1)
    assert response.status_code == 200
    assert response.json()["rule_version"] == 1
    assert response.json()["result"] is True


@pytest.mark.parametrize("field", RESERVED)
def test_reserved_field_keys_rejected_on_create_edit_and_atomic_import(client, field):
    invalid = _payload(field_defs=[field], prompt_template="{" + field + "}")
    assert client.post("/admin/rules", json=invalid).status_code == 422
    _create(client)
    assert client.put("/admin/rules/RV", json=invalid).status_code == 422
    before = _versions(client)
    assert _upload(client, [_payload(description="would append"), {**invalid, "id": "BAD"}]).status_code == 422
    assert _versions(client) == before
    assert client.get("/admin/rules/BAD").status_code == 404


def test_output_schema_properties_can_use_metadata_names(client):
    schema = {"type": "object", "properties": {"rule_version": {"type": "integer"}}, "required": ["rule_version"], "additionalProperties": False}
    _create(client, rule_type="custom", output_schema=schema)
    assert _version(client, 1)["config"]["output_schema"] == schema


def test_compare_returns_rule_name_and_version_name_of_selected_version(client, stub_llm):
    _create(client, name="V1规则名", version_name="基线版")
    assert _put(client, name="V2规则名", version_name="候选版").status_code == 200
    v1 = _compare(client, 1)
    assert v1.status_code == 200
    assert v1.json()["rule_name"] == "V1规则名"
    assert v1.json()["version_name"] == "基线版"
    v2 = _compare(client)
    assert v2.status_code == 200
    assert v2.json()["rule_name"] == "V2规则名"
    assert v2.json()["version_name"] == "候选版"


@pytest.mark.parametrize("legacy_field", ["rule_version", "rule_name", "version_name"])
def test_legacy_reserved_field_is_rejected_only_when_used(client, db, stub_llm, legacy_field):
    repo_rules.create(db, _payload(field_defs=[legacy_field], prompt_template="{" + legacy_field + "}"))
    db.commit()
    # Existing storage is readable; selecting the incompatible config is refused
    # before prompt rendering or any model call.
    assert _get(client)["latest_version"] == 1
    response = _compare(client, 1, **{legacy_field: {"value": "legacy input"}})
    assert response.status_code == 422
    assert "保留字" in response.json()["detail"]
    assert stub_llm["calls"] == []


def test_noop_ignores_schema_key_order_but_preserves_array_order_and_prompt_whitespace(client):
    schema = {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a", "b"], "additionalProperties": False}
    _create(client, rule_type="custom", output_schema=schema)
    reordered = {"additionalProperties": False, "required": ["a", "b"], "properties": {"b": {"type": "string"}, "a": {"type": "string"}}, "type": "object"}
    same = _put(client, rule_type="custom", output_schema=reordered)
    assert same.status_code == 200 and same.json()["changed"] is False
    assert _get(client)["latest_version"] == 1
    reordered["required"] = ["b", "a"]
    assert _put(client, rule_type="custom", output_schema=reordered).json()["rule_version"] == 2
    assert _put(client, rule_type="custom", output_schema=reordered, prompt_template=CONFIG["prompt_template"] + " ").json()["rule_version"] == 3


def test_missing_overwrite_target_does_not_create_a_version(client):
    _create(client)
    before = _versions(client)
    assert _put(client, version=9, description="must not append").status_code == 404
    assert _versions(client) == before


@pytest.mark.parametrize("operation", ["create", "append", "rename"])
def test_version_name_is_limited_to_200_characters(client, operation):
    if operation == "create":
        response = client.post("/admin/rules", json=_payload(version_name="名" * 201))
    else:
        _create(client)
        if operation == "append":
            response = _put(client, version_name="名" * 201)
        else:
            response = client.patch("/admin/rules/RV/versions/1/name", json={"name": "名" * 201})
    assert response.status_code == 422


def test_import_appends_only_changed_config_inherits_name_and_preserves_pin(client):
    _create(client, version_name="继承名称")
    assert _put(client, description="V2").status_code == 200
    assert client.put("/admin/rules/RV/default-version", json={"version": 1}).status_code == 200
    before = _get(client)
    unchanged = _upload(client, [_payload(description="V2")])
    assert unchanged.status_code == 200
    assert _get(client)["latest_version"] == 2
    assert _get(client)["revision"] == before["revision"]
    changed = _upload(client, [_payload(description="V3"), _payload(id="NEW")])
    assert changed.status_code == 200
    rule = _get(client)
    assert rule["latest_version"] == 3 and rule["default_version"] == 1
    assert rule["version_name"] == "继承名称"
    assert _get(client, "NEW")["latest_version"] == 1
    assert _get(client, "NEW")["version_name"] == ""


def test_export_contains_latest_config_and_name_without_version_state(client):
    _create(client, version_name="V1名")
    assert _put(client, description="最新配置", version_name="V2名").status_code == 200
    assert client.put("/admin/rules/RV/default-version", json={"version": 1}).status_code == 200
    response = client.get("/admin/export")
    assert response.status_code == 200
    rule = yaml.safe_load(response.text)["rules"][0]
    assert rule["description"] == "最新配置" and rule["version_name"] == "V2名"
    assert not {"versions", "default_version", "latest_version", "revision", "version"}.intersection(rule)


def test_diff_static_route_and_name_only_change_are_config_equal(client):
    _create(client, version_name="甲")
    assert _put(client, version_name="乙").status_code == 200
    response = client.get("/admin/rules/RV/versions/diff?from_version=1&to_version=2")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "rule_id": "RV", "from_version": 1, "to_version": 2,
        "from_name": "甲", "to_name": "乙", "equal": True, "changes": [],
    }


def test_diff_exposes_prompt_line_changes_and_missing_version_is_404(client):
    _create(client, prompt_template="第一行\n第二行 {left} {right}\n")
    assert _put(client, prompt_template="第一行\n修改行 {left} {right}\n").status_code == 200
    response = client.get("/admin/rules/RV/versions/diff?from_version=1&to_version=2")
    assert response.status_code == 200
    body = response.json()
    assert body["equal"] is False
    change = next(item for item in body["changes"] if item["field"] == "prompt_template")
    assert change["kind"] == "changed" and change["lines"]
    assert client.get("/admin/rules/RV/versions/diff?from_version=1&to_version=99").status_code == 404
