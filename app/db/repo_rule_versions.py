"""Rule version snapshots and CAS-serialized mutations. Never commits."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, attributes, defer

from app.db.models import RULE_CONFIG_FIELDS, Rule, RuleVersion


class VersionError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def revision_token(rule: Rule) -> str:
    """An opaque ETag-like token independent of second-resolution timestamps."""
    return hashlib.sha256(f"rule:{rule.id}:{rule.revision}".encode()).hexdigest()


def validate_name(name: Any) -> str:
    if not isinstance(name, str) or len(name) > 200:
        raise VersionError(422, "版本名称必须是最多 200 个字符的字符串")
    return name


def _version_number(version: Any) -> int:
    if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 2147483647:
        raise VersionError(422, "版本号必须是 1 到 2147483647 的整数")
    return version


def _current(
    db: Session, rule: Rule, *, expected_revision: str | None = None, lock: bool = False
) -> Rule:
    if rule.id is None:
        raise VersionError(404, "规则不存在")
    stmt = select(Rule).where(Rule.id == rule.id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update()
    with db.no_autoflush:
        current = db.scalars(stmt).first()
    if current is None:
        raise VersionError(404, "规则不存在")
    if expected_revision is not None:
        token = expected_revision.strip().strip('"')
        if token != revision_token(current):
            raise VersionError(409, "规则已被修改，请刷新后重试")
    return current


def _claim(db: Session, rule: Rule, changes: dict[str, Any] | None = None) -> None:
    """Claim the observed revision before any child write or number allocation."""
    values = dict(changes or {})
    values["revision"] = rule.revision + 1
    try:
        result = cast(CursorResult[Any], db.execute(
            update(Rule).where(Rule.id == rule.id, Rule.revision == rule.revision)
            .values(**values).execution_options(synchronize_session=False)
        ))
    except OperationalError as exc:
        # SQLite cannot upgrade an obsolete read snapshot to a writer. This is
        # the same optimistic conflict as a failed CAS, never a blind retry.
        if db.get_bind().dialect.name == "sqlite" and any(
            word in str(exc).lower() for word in ("locked", "busy")
        ):
            raise VersionError(409, "规则已被并发修改，请刷新后重试") from exc
        raise
    if result.rowcount != 1:
        raise VersionError(409, "规则已被修改，请刷新后重试")
    db.refresh(rule)
    db.expire(rule, ["project"])
    _reload_metadata(db, rule)


def _reload_metadata(db: Session, rule: Rule) -> None:
    # A preceding nonlocking GET may have established a MySQL repeatable-read
    # snapshot. Match the locked parent with current child reads, without loading
    # every historical prompt/configuration merely to return names and counts.
    rows = list(db.scalars(
        select(RuleVersion).where(RuleVersion.rule_pk == rule.id)
        .options(defer(RuleVersion.config)).order_by(RuleVersion.version)
        .with_for_update().execution_options(populate_existing=True)
    ))
    attributes.set_committed_value(rule, "versions", rows)


def _row(db: Session, rule: Rule, version: int, *, lock: bool = False) -> RuleVersion:
    version = _version_number(version)
    stmt = select(RuleVersion).where(
        RuleVersion.rule_pk == rule.id, RuleVersion.version == version
    ).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update()
    row = db.scalars(stmt).first()
    if row is None:
        raise VersionError(404, f"版本 V{version} 不存在")
    return row


def _public(row: RuleVersion, *, include_config: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "version": row.version,
        "name": row.name,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_config:
        out["config"] = deepcopy(row.config)
    return out


def list_versions(db: Session, rule: Rule) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(RuleVersion).where(RuleVersion.rule_pk == rule.id)
        .options(defer(RuleVersion.config))
        .order_by(RuleVersion.version.desc())
    ).all()
    return [_public(row) for row in rows]


def get_version(db: Session, rule: Rule, version: int) -> dict[str, Any]:
    return _public(_row(db, rule, version), include_config=True)


def resolve(db: Session, rule: Rule, version: int | None = None) -> dict[str, Any]:
    current = _current(db, rule)
    selected = version if version is not None else current.default_version
    if selected is None:
        selected = current.latest_version
    return get_version(db, current, selected)


def normalized_config(data: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """Keep legacy normalization while preserving prompt whitespace and arrays."""
    config = deepcopy(base)
    config_fields = set(data).intersection(RULE_CONFIG_FIELDS)
    for key in config_fields:
        value = deepcopy(data[key])
        if key in ("name", "description", "system_prompt"):
            value = value or ""
        elif key == "field_defs":
            value = list(value) if value else None
        elif key == "require_field_name":
            value = bool(value)
        elif key == "rule_type":
            value = value or "judge"
        config[key] = value
    if config_fields and (config["rule_type"] == "judge" or "output_schema" not in data):
        config["output_schema"] = None
    return config


def write_configuration(
    db: Session, rule: Rule, data: dict[str, Any], *,
    project_id: int | None = None, set_project: bool = False,
    expected_revision: str | None = None,
) -> Rule:
    """Append by default; an explicit data.version overwrites that snapshot."""
    current = _current(db, rule, expected_revision=expected_revision, lock=True)
    overwrite = data.get("version") is not None
    target_number = data["version"] if overwrite else current.latest_version
    target = _row(db, current, target_number, lock=True)
    config = normalized_config(data, target.config)
    name = validate_name(data["version_name"] if "version_name" in data else target.name)
    changes: dict[str, Any] = {}
    if "id" in data and data["id"] != current.rule_id:
        changes["rule_id"] = data["id"]
    if set_project and project_id != current.project_id:
        changes["project_id"] = project_id
    if "sort_order" in data and data["sort_order"] != current.sort_order:
        changes["sort_order"] = data["sort_order"]
    changed = (
        json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        != json.dumps(target.config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        or name != target.name
    )
    if not changed and not changes:
        _reload_metadata(db, current)
        return current
    if changed and not overwrite:
        number = current.version_seq + 1
        if number > 2147483647:
            raise VersionError(409, "版本编号已达到上限，无法新增版本")
        changes.update(config)
        changes.update(latest_version=number, version_seq=number)
        _claim(db, current, changes)
        db.add(RuleVersion(rule_pk=current.id, version=number, name=name, config=config))
    else:
        if changed and target.version == current.latest_version:
            changes.update(config)
        _claim(db, current, changes)
        if changed:
            target.config = deepcopy(config)
            target.name = name
    db.flush()
    _reload_metadata(db, current)
    return current


def set_default(
    db: Session, rule: Rule, version: int | None, *, expected_revision: str | None = None
) -> Rule:
    current = _current(db, rule, expected_revision=expected_revision, lock=True)
    if version is not None:
        _row(db, current, version, lock=True)
    if current.default_version != version:
        _claim(db, current, {"default_version": version})
        db.flush()
    else:
        _reload_metadata(db, current)
    return current


def rename(
    db: Session, rule: Rule, version: int, name: str, *, expected_revision: str | None = None
) -> Rule:
    name = validate_name(name)
    current = _current(db, rule, expected_revision=expected_revision, lock=True)
    target = _row(db, current, version, lock=True)
    if target.name != name:
        _claim(db, current)
        target.name = name
        db.flush()
    _reload_metadata(db, current)
    return current


def delete(
    db: Session, rule: Rule, version: int, *, expected_revision: str | None = None
) -> Rule:
    current = _current(db, rule, expected_revision=expected_revision, lock=True)
    target = _row(db, current, version, lock=True)
    if target.version == current.latest_version:
        raise VersionError(409, "不能删除最新版本")
    if target.version == current.default_version:
        raise VersionError(409, "不能删除默认执行版本，请先修改默认版本")
    _claim(db, current)
    db.delete(target)
    db.flush()
    _reload_metadata(db, current)
    return current
