"""Small, idempotent schema migrations applied during application startup."""

from __future__ import annotations

import logging
from typing import cast

from sqlalchemy import Engine, JSON, Table, inspect, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.db.models import Rule, RuleVersion, rule_config_snapshot

log = logging.getLogger("aicheck.db")

_ADDITIVE_COLUMNS = {
    "rules": {
        "rule_type": "VARCHAR(16) NOT NULL DEFAULT 'judge'",
        "output_schema": "JSON NULL",
        "revision": "INTEGER NOT NULL DEFAULT 1",
        "latest_version": "INTEGER NOT NULL DEFAULT 1",
        "default_version": "INTEGER NULL",
        "version_seq": "INTEGER NOT NULL DEFAULT 1",
    },
    "compare_history": {
        "rule_type": "VARCHAR(16) NOT NULL DEFAULT 'judge'",
        "rule_version": "INTEGER NULL",
        "version_name": "VARCHAR(200) NULL",
        "rule_config_snapshot": "JSON NULL",
        "requested_version": "INTEGER NULL",
    },
}


def _quoted(engine: Engine, identifier: str) -> str:
    return engine.dialect.identifier_preparer.quote(identifier)


def _column_names(engine: Engine, table: str) -> set[str]:
    inspector = inspect(engine)
    if not inspector.has_table(table):
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def _add_column_if_missing(
    engine: Engine, table: str, column: str, definition: str
) -> bool:
    if not inspect(engine).has_table(table):
        return False
    if column in _column_names(engine, table):
        return False

    table_sql = _quoted(engine, table)
    column_sql = _quoted(engine, column)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(f"ALTER TABLE {table_sql} ADD COLUMN {column_sql} {definition}")
            )
    except (OperationalError, ProgrammingError):
        # Multiple service instances can observe the same missing column.
        if column in _column_names(engine, table):
            return False
        raise

    log.info("数据库迁移：已为 %s 添加字段 %s", table, column)
    return True


def _is_json_type(column_type: object) -> bool:
    visit_name = getattr(column_type, "__visit_name__", "").lower()
    return isinstance(column_type, JSON) or visit_name == "json"


def _convert_history_result(engine: Engine) -> bool:
    """Convert legacy boolean history results to JSON without losing rows.

    ``result_json`` acts as a recoverable staging column if startup is
    interrupted between adding the column and promoting it to ``result``.
    """
    names = _column_names(engine, "compare_history")
    if not names:
        return False

    columns = {
        column["name"]: column
        for column in inspect(engine).get_columns("compare_history")
    }
    result_exists = "result" in columns
    staging_exists = "result_json" in columns
    if result_exists and _is_json_type(columns["result"]["type"]):
        return False
    if not result_exists and not staging_exists:
        raise RuntimeError("compare_history 缺少 result 字段，无法自动迁移历史结果")

    table_sql = _quoted(engine, "compare_history")
    result_sql = _quoted(engine, "result")
    staging_sql = _quoted(engine, "result_json")
    changed = False

    if result_exists and not staging_exists:
        _add_column_if_missing(engine, "compare_history", "result_json", "JSON NULL")
        staging_exists = True
        changed = True

    if result_exists and staging_exists:
        # The source column is the legacy 0/1 value. JSON scalar booleans are
        # used so existing judge history keeps its public true/false shape.
        if engine.dialect.name == "sqlite":
            expression = f"CASE WHEN {result_sql} <> 0 THEN 'true' ELSE 'false' END"
        elif engine.dialect.name == "mysql":
            expression = f"JSON_EXTRACT(IF({result_sql} <> 0, 'true', 'false'), '$')"
        else:
            raise RuntimeError(
                f"暂不支持 {engine.dialect.name} 数据库的历史结果类型迁移"
            )
        try:
            with engine.begin() as conn:
                conn.execute(text(
                    f"UPDATE {table_sql} SET {staging_sql} = {expression} "
                    f"WHERE {staging_sql} IS NULL"
                ))
        except (OperationalError, ProgrammingError):
            # A parallel startup may have promoted the column between inspect
            # and UPDATE, removing the staging column we were about to update.
            refreshed = {
                column["name"]: column
                for column in inspect(engine).get_columns("compare_history")
            }
            if "result" in refreshed and _is_json_type(refreshed["result"]["type"]):
                return True
            raise

    latest_names = _column_names(engine, "compare_history")
    if "result_json" not in latest_names:
        return changed
    if "result" in latest_names and _is_json_type(
        next(
            column["type"]
            for column in inspect(engine).get_columns("compare_history")
            if column["name"] == "result"
        )
    ):
        return changed

    try:
        with engine.begin() as conn:
            if engine.dialect.name == "sqlite":
                if "result" in latest_names:
                    conn.execute(text(f"ALTER TABLE {table_sql} DROP COLUMN {result_sql}"))
                conn.execute(text(
                    f"ALTER TABLE {table_sql} RENAME COLUMN {staging_sql} TO {result_sql}"
                ))
            elif engine.dialect.name == "mysql":
                if "result" in latest_names:
                    conn.execute(text(
                        f"ALTER TABLE {table_sql} DROP COLUMN {result_sql}, "
                        f"CHANGE COLUMN {staging_sql} {result_sql} JSON NOT NULL"
                    ))
                else:
                    conn.execute(text(
                        f"ALTER TABLE {table_sql} CHANGE COLUMN "
                        f"{staging_sql} {result_sql} JSON NOT NULL"
                    ))
            else:
                raise RuntimeError(
                    f"暂不支持 {engine.dialect.name} 数据库的历史结果类型迁移"
                )
    except (OperationalError, ProgrammingError):
        # Another instance may have completed the promotion after our inspect.
        refreshed = {
            column["name"]: column
            for column in inspect(engine).get_columns("compare_history")
        }
        if "result" in refreshed and _is_json_type(refreshed["result"]["type"]):
            return changed
        raise

    log.info("数据库迁移：compare_history.result 已升级为 JSON")
    return True


def _backfill_rule_versions(engine: Engine) -> None:
    """Capture current legacy rules once; never invent past execution snapshots."""
    if not inspect(engine).has_table("rules"):
        return
    # migrate_schema is also callable independently from bootstrap/create_all.
    try:
        cast(Table, RuleVersion.__table__).create(engine, checkfirst=True)
    except (OperationalError, ProgrammingError):
        if not inspect(engine).has_table("rule_versions"):
            raise
    missing = ~select(RuleVersion.rule_pk).where(RuleVersion.rule_pk == Rule.id).exists()
    with Session(engine, autoflush=False) as db:
        if engine.dialect.name == "sqlite":
            # Acquire the SQLite writer reservation before creating a read
            # snapshot, so concurrent startup cannot both insert legacy V1.
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        rules = list(db.scalars(select(Rule).where(missing).order_by(Rule.id).with_for_update()))
        for rule in rules:
            # Recheck under the parent-row lock for concurrent startup on MySQL.
            if db.scalar(
                select(RuleVersion.version).where(RuleVersion.rule_pk == rule.id).with_for_update()
            ) is not None:
                continue
            db.add(RuleVersion(rule_pk=rule.id, version=1, name="", config=rule_config_snapshot(rule)))
            rule.latest_version = 1
            rule.version_seq = 1
            rule.default_version = None
        db.commit()
    if rules:
        log.info("数据库迁移：已为 %d 条旧规则初始化 V1", len(rules))


def migrate_schema(engine: Engine) -> None:
    """Apply additive upgrades and initialize each legacy rule's V1 once."""
    for table, columns in _ADDITIVE_COLUMNS.items():
        for column, definition in columns.items():
            _add_column_if_missing(engine, table, column, definition)
    _convert_history_result(engine)
    _backfill_rule_versions(engine)

