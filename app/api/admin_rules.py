"""规则 CRUD 后端,服务 UI 的增删改查。

数据流:
    UI <--HTTP--> 本模块 <--repo_rules--> MySQL

规则真源已是 MySQL。``config/rules.yaml`` 只在导入导出时参与,见
``app/api/admin_import_export.py``。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db import repo_projects, repo_rules, repo_rule_versions
from app.core.rule_version_diff import compare_configs
from app.db.session import get_db
from app.schemas.rules import DefaultVersionIn, RuleIn, RuleOut, VersionNameIn  # noqa: F401
from app.schemas.versions import VersionNumber

router = APIRouter(tags=["admin-rules"])
log = logging.getLogger("aicheck.admin.rules")

UNASSIGNED = "__none__"


def _resolve_project_id(db: Session, key: str | None) -> int | None:
    """项目 key → id。key 为空返 None(未分组);key 不存在返 422。"""
    if not key:
        return None
    project = repo_projects.get_by_key(db, key)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"项目不存在: {key}",
        )
    return project.id


@router.get("/rules", summary="列出所有规则")
def list_all_rules(
    project: str | None = Query(
        None, description=f"按项目 key 筛选；传 {UNASSIGNED} 查未分组"
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if project == UNASSIGNED:
        rows = repo_rules.list_rules(db, unassigned=True)
    else:
        rows = repo_rules.list_rules(db, project_key=project)
    items = [repo_rules.to_api_dict(r) for r in rows]
    return {"count": len(items), "rules": items}


@router.get("/rules/{rule_id}", summary="按 id 查询单条规则")
def get_single_rule(rule_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    row = repo_rules.get_by_rule_id(db, rule_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"rule_id 不存在: {rule_id}",
        )
    return repo_rules.to_api_dict(row)


@router.post("/rules", summary="新增规则", status_code=status.HTTP_201_CREATED)
def create_rule(payload: RuleIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.version is not None:
        raise HTTPException(422, "新增规则不能指定覆盖版本")
    if repo_rules.get_by_rule_id(db, payload.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"rule_id 已存在: {payload.id}",
        )

    project_id = _resolve_project_id(db, payload.project)
    data = payload.model_dump()
    data.pop("project", None)
    if "version_name" not in payload.model_fields_set:
        data.pop("version_name", None)

    row = repo_rules.create(db, data, project_id=project_id)
    db.commit()

    n = repo_rules.count(db)
    log.info("新增规则 id=%s,当前共 %d 条", payload.id, n)
    return {"status": "ok", "rule_id": payload.id, "rules_loaded": n,
            "rule_version": 1, "revision": repo_rule_versions.revision_token(row), "changed": True}


@router.put("/rules/{rule_id}", summary="按 id 全量修改规则(支持 rename:body.id != url id)")
def update_rule(
    rule_id: str, payload: RuleIn, db: Session = Depends(get_db),
    revision: str | None = Header(None, alias="X-Rule-Revision"),
) -> dict[str, Any]:
    row = repo_rules.get_by_rule_id(db, rule_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"rule_id 不存在: {rule_id}",
        )

    if payload.id != rule_id:
        clash = repo_rules.get_by_rule_id(db, payload.id)
        if clash is not None and clash.id != row.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"目标 id 已被占用: {payload.id}",
            )

    project_id = _resolve_project_id(db, payload.project)
    # 全量配置保存必须保留 NULL：例如清空自定义字段时要切回默认字段键。
    data = payload.model_dump()
    data.pop("project", None)
    if "version_name" not in payload.model_fields_set:
        data.pop("version_name", None)

    # Compare this save with the state actually locked for writing, not an
    # earlier nonlocking read that another writer may already have superseded.
    row = repo_rule_versions._current(
        db, row, expected_revision=revision, lock=True
    )
    before = repo_rule_versions.revision_token(row)
    row = repo_rules.update(
        db, row, data, project_id=project_id, set_project=True, expected_revision=revision
    )
    db.commit()

    n = repo_rules.count(db)
    if payload.id != rule_id:
        log.info("更新规则 id=%s → %s,当前共 %d 条", rule_id, payload.id, n)
    else:
        log.info("更新规则 id=%s,当前共 %d 条", rule_id, n)
    after = repo_rule_versions.revision_token(row)
    return {"status": "ok", "rule_id": payload.id, "rules_loaded": n,
            "rule_version": payload.version or row.latest_version,
            "revision": after, "changed": before != after}


@router.delete("/rules/{rule_id}", summary="按 id 删除规则")
def delete_rule(
    rule_id: str, db: Session = Depends(get_db),
    revision: str | None = Header(None, alias="X-Rule-Revision"),
) -> dict[str, Any]:
    row = repo_rules.get_by_rule_id(db, rule_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"rule_id 不存在: {rule_id}",
        )

    repo_rules.delete(db, row, expected_revision=revision)
    db.commit()

    n = repo_rules.count(db)
    log.info("删除规则 id=%s,当前共 %d 条", rule_id, n)
    return {"status": "ok", "rule_id": rule_id, "rules_loaded": n}


def _rule_or_404(db: Session, rule_id: str):
    row = repo_rules.get_by_rule_id(db, rule_id)
    if row is None:
        raise HTTPException(404, f"rule_id 不存在: {rule_id}")
    return row


def _version_envelope(db: Session, row) -> dict[str, Any]:
    return {
        "rule_id": row.rule_id,
        "revision": repo_rule_versions.revision_token(row),
        "latest_version": row.latest_version,
        "default_version": row.default_version,
        "versions": repo_rule_versions.list_versions(db, row),
    }


@router.get("/rules/{rule_id}/versions", summary="倒序列出规则配置版本")
def list_rule_versions(rule_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _version_envelope(db, _rule_or_404(db, rule_id))


# Keep this static path before /versions/{version}.
@router.get("/rules/{rule_id}/versions/diff", summary="比较两个现有配置版本")
def diff_rule_versions(
    rule_id: str,
    from_version: VersionNumber = Query(...),
    to_version: VersionNumber = Query(...),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = _rule_or_404(db, rule_id)
    before = repo_rule_versions.get_version(db, row, from_version)
    after = repo_rule_versions.get_version(db, row, to_version)
    changes = compare_configs(before["config"], after["config"])
    return {
        "rule_id": row.rule_id, "from_version": from_version, "to_version": to_version,
        "from_name": before["name"], "to_name": after["name"],
        "equal": not changes, "changes": changes,
    }


@router.get("/rules/{rule_id}/versions/{version}", summary="只读查看一个规则配置版本")
def get_rule_version(
    rule_id: str, version: VersionNumber, db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = _rule_or_404(db, rule_id)
    return {
        "rule_id": row.rule_id, "revision": repo_rule_versions.revision_token(row),
        "latest_version": row.latest_version, "default_version": row.default_version,
        **repo_rule_versions.get_version(db, row, version),
    }


@router.put("/rules/{rule_id}/default-version", summary="设置规则默认执行版本")
def set_rule_default_version(
    rule_id: str, payload: DefaultVersionIn, db: Session = Depends(get_db),
    revision: str | None = Header(None, alias="X-Rule-Revision"),
) -> dict[str, Any]:
    row = repo_rule_versions.set_default(
        db, _rule_or_404(db, rule_id), payload.version, expected_revision=revision
    )
    db.commit()
    return _version_envelope(db, row)


@router.patch("/rules/{rule_id}/versions/{version}/name", summary="单独设置版本名称")
def rename_rule_version(
    rule_id: str, version: VersionNumber, payload: VersionNameIn,
    db: Session = Depends(get_db),
    revision: str | None = Header(None, alias="X-Rule-Revision"),
) -> dict[str, Any]:
    row = repo_rule_versions.rename(
        db, _rule_or_404(db, rule_id), version, payload.name, expected_revision=revision
    )
    db.commit()
    return _version_envelope(db, row)


@router.delete("/rules/{rule_id}/versions/{version}", summary="永久删除非最新、非默认的配置版本")
def delete_rule_version(
    rule_id: str, version: VersionNumber, db: Session = Depends(get_db),
    revision: str | None = Header(None, alias="X-Rule-Revision"),
) -> dict[str, Any]:
    row = repo_rule_versions.delete(
        db, _rule_or_404(db, rule_id), version, expected_revision=revision
    )
    db.commit()
    return _version_envelope(db, row)
