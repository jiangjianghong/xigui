"""``POST /compare`` 路由实现。

业务流程：
1. 按 ``rule_id`` 在最新规则列表（mtime 自动 reload）里查规则配置。
2. 由规则算出「有序合法字段键」，校验请求键与之完全相等（不等返 422）。
3. 通过 registry 构造 ``LLMRule``，调 ``compare([(key, value, name), ...])``。
4. 计算耗时，把 ``CompareResult`` 转 ``CompareResponse``，按同样的键平铺回显。
5. 异常按矩阵映射 HTTP 状态码。

字段键校验之所以在这里而不在 Pydantic 模型里，是因为键集合依赖 ``rule_id``
查出的规则配置，而模型校验跑在路由函数体之前，那时还不知道是哪条规则。
"""

from __future__ import annotations

from copy import deepcopy
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.llm_client import LLMTimeout, LLMUpstreamError
from app.db import repo_history, repo_rules, repo_rule_versions
from app.db.session import get_db
from app.rules.field_keys import RESERVED_FIELD_IDS, field_keys_for
from app.rules.base import LLMOutputError
from app.rules.registry import build_rule, should_require_field_name
from app.schemas.compare import CompareRequest, CompareResponse, Cost
from app.schemas.versions import VersionNumber

router = APIRouter(tags=["compare"])
log = logging.getLogger("aicheck.compare")


def _validate_field_keys(rule_id: str, expected: list[str], got: set[str]) -> None:
    """校验请求键与规则键集合完全相等。不等则抛 422。

    少传、多传、拼错都在这里拦下——若放行,拼错的键会让模板占位符渲染成
    字面量,LLM 拿到 ``{field_b}`` 这种垃圾输入却仍返回 200。
    """
    missing = [k for k in expected if k not in got]
    unexpected = sorted(got - set(expected))
    if not missing and not unexpected:
        return
    parts = []
    if missing:
        parts.append(f"缺少字段: {', '.join(missing)}")
    if unexpected:
        parts.append(f"不接受字段: {', '.join(unexpected)}")
    detail = f"rule {rule_id} " + "；".join(parts)
    if expected:
        detail += f"（本规则需要: {', '.join(expected)}）"
    log.warning("字段键不匹配 rule_id=%s %s", rule_id, detail)
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


@router.post(
    "/compare",
    response_model=CompareResponse,
    response_model_exclude_none=True,
    summary="按指定规则比对若干字段",
)
def compare(
    req: CompareRequest, db: Session = Depends(get_db),
    version: VersionNumber | None = Query(None, description="显式选择规则版本；省略采用固定默认或最新"),
) -> CompareResponse:
    t0 = time.perf_counter()
    inputs = req.field_inputs()
    log.info("收到比对请求 rule_id=%s fields=%d", req.rule_id, len(inputs))

    rule_row = repo_rules.get_by_rule_id(db, req.rule_id)
    if rule_row is None:
        log.warning("rule_id 不存在: %s", req.rule_id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"rule_id 不存在: {req.rule_id}",
        )
    selected = repo_rule_versions.resolve(db, rule_row, version)
    # 在调用模型之前完全脱离 ORM，后续覆盖/删除规则或版本不改变在途调用。
    rule_cfg = {"id": req.rule_id, **deepcopy(selected["config"])}
    actual_version = selected["version"]
    version_name = selected["name"] or ""
    rule_name = rule_cfg.get("name") or ""
    project_key = rule_row.project.key if rule_row.project else None
    project_name = rule_row.project.name if rule_row.project else None
    raw_request = deepcopy(req.model_dump())

    expected_keys = field_keys_for(rule_cfg)
    conflicts = sorted((set(expected_keys) | set(inputs)) & RESERVED_FIELD_IDS)
    if conflicts:
        # 不在启动时扫描旧数据；只拒绝实际遇到的冲突，且必须早于模型调用。
        raise HTTPException(
            422, f"规则输入字段与接口顶层保留字冲突: {', '.join(conflicts)}"
        )
    _validate_field_keys(req.rule_id, expected_keys, set(inputs))
    # 校验已保证两者相等,按规则顺序排列
    ordered = [(k, inputs[k]) for k in expected_keys]

    # 规则级别的 name 必填校验:仅当 yaml 显式 require_field_name=true 时生效。
    if should_require_field_name(rule_cfg):
        missing = [
            f"{key}.name" for key, f in ordered if not (f.name or "").strip()
        ]
        if missing:
            log.warning("rule %s 要求 name 必填,缺失: %s", req.rule_id, missing)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"rule {req.rule_id} 要求 {', '.join(missing)} 必填",
            )

    try:
        rule = build_rule(deepcopy(rule_cfg))
    except ValueError as e:
        # 规则配置写错了(缺 id 等),运维问题,返 500 让人去查 yaml
        log.error("rules.yaml 配置错误: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"规则配置错误: {e}",
        ) from e

    try:
        res = rule.compare([(k, f.value, f.name) for k, f in ordered])
    except LLMTimeout as e:
        log.error("LLM 调用超时 rule_id=%s: %s", req.rule_id, e)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"LLM 调用超时: {e}",
        ) from e
    except LLMUpstreamError as e:
        log.error("LLM 上游错误 rule_id=%s: %s", req.rule_id, e)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM 上游错误: {e}",
        ) from e
    except LLMOutputError as e:
        log.error("LLM 输出格式无效 rule_id=%s: %s", req.rule_id, e)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM 输出格式无效: {e}",
        ) from e
    except Exception as e:  # noqa: BLE001
        log.exception("规则执行未捕获异常 rule_id=%s", req.rule_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    result_kind = (
        "boolean" if type(res.match) is bool
        else "string" if isinstance(res.match, str)
        else "json"
    )
    log.info(
        "比对完成 rule_id=%s type=%s result_kind=%s ms=%d usage=%s reason=%r",
        req.rule_id, rule_cfg.get("rule_type", "judge"), result_kind,
        elapsed_ms, res.usage, res.reason[:200],
    )
    # extra 字段可能含 LLM 原始返回片段，仅 debug 级别打印
    log.debug("extra rule_id=%s extra=%s", req.rule_id, res.extra)

    # 记录历史。写失败不能拖垮本次比对——LLM 已调用、费用已产生、结果已算出,
    # 因记流水失败而丢弃结果不合理。
    try:
        repo_history.add(db, {
            "rule_id": req.rule_id,
            "rule_name": rule_name,
            "rule_type": rule_cfg.get("rule_type", "judge"),
            "rule_version": actual_version,
            "version_name": version_name,
            "rule_config_snapshot": deepcopy(rule_cfg),
            "requested_version": version,
            "project_key": project_key,
            "project_name": project_name,
            "fields": [{"key": k, **f.model_dump()} for k, f in ordered],
            "result": res.match,
            "reason": res.reason,
            "time_ms": elapsed_ms,
            "cost": res.usage or {},
            "raw_request": raw_request,
        })
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("历史写入失败,已忽略 rule_id=%s", req.rule_id)

    return CompareResponse(
        rule_id=req.rule_id,
        rule_name=rule_name,
        rule_version=actual_version,
        version_name=version_name,
        rule_type=rule_cfg.get("rule_type", "judge"),
        result=res.match,
        reason=res.reason,
        time=elapsed_ms,
        cost=Cost(**(res.usage or {})),
        fields=dict(ordered),
    )
