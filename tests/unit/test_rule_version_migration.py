"""旧库版本补齐：保留全局身份，只保存现状 V1，不伪造历史。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.db import bootstrap, repo_rules
from app.db.migrations import migrate_schema
from app.db.models import Base, CompareHistory, Rule, RuleVersion


def _legacy_schema(engine):
    # Hand-written legacy schema intentionally has no version columns/table,
    # rule_type/output_schema, or history snapshot columns.
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE projects (
                id INTEGER PRIMARY KEY, key VARCHAR(64) NOT NULL UNIQUE,
                name VARCHAR(128) NOT NULL, description VARCHAR(512) NOT NULL,
                sort_order INTEGER NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """))
        connection.execute(text("""
            CREATE TABLE rules (
                id INTEGER PRIMARY KEY, rule_id VARCHAR(64) NOT NULL UNIQUE,
                project_id INTEGER, name VARCHAR(128) NOT NULL,
                description VARCHAR(512) NOT NULL, field_defs JSON,
                require_field_name BOOLEAN NOT NULL, system_prompt TEXT,
                prompt_template TEXT NOT NULL, sort_order INTEGER NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            )
        """))
        connection.execute(text("""
            CREATE TABLE compare_history (
                id INTEGER PRIMARY KEY, rule_id VARCHAR(64) NOT NULL,
                rule_name VARCHAR(128) NOT NULL, project_key VARCHAR(64),
                project_name VARCHAR(128), fields JSON NOT NULL,
                result BOOLEAN NOT NULL, reason TEXT, time_ms INTEGER NOT NULL,
                cost JSON, raw_request JSON,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """))
        connection.execute(text("""
            INSERT INTO projects (id, key, name, description, sort_order)
            VALUES (7, 'legacy_project', '旧项目', '保留项目', 3)
        """))
        connection.execute(text("""
            INSERT INTO rules
              (id, rule_id, project_id, name, description, field_defs,
               require_field_name, system_prompt, prompt_template, sort_order)
            VALUES
              (41, 'LEGACY', 7, '旧规则', '保留配置', '["rule_version"]',
               1, '原系统提示 ', '原模板 {rule_version}', 19)
        """))
        connection.execute(text("""
            INSERT INTO compare_history
              (id, rule_id, rule_name, project_key, project_name, fields,
               result, reason, time_ms, cost, raw_request)
            VALUES
              (91, 'LEGACY', '更早规则名', 'past_project', '更早项目', '[]',
               1, '旧结果', 12, '{}', '{"rule_id":"LEGACY"}')
        """))


def test_legacy_upgrade_twice_preserves_identity_and_only_backfills_current_v1(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy-versions.sqlite3').as_posix()}")
    try:
        _legacy_schema(engine)
        bootstrap.ensure_tables(engine)
        bootstrap.ensure_tables(engine)

        with Session(engine, expire_on_commit=False) as db:
            rule = repo_rules.get_by_rule_id(db, "LEGACY")
            assert rule is not None
            assert (rule.id, rule.rule_id, rule.project_id, rule.sort_order) == (41, "LEGACY", 7, 19)
            assert rule.latest_version == 1 and rule.version_seq == 1
            assert rule.default_version is None and rule.revision == 1
            versions = db.scalars(select(RuleVersion).where(RuleVersion.rule_pk == 41)).all()
            assert len(versions) == 1
            version = versions[0]
            assert version.version == 1 and version.name == ""
            assert version.config == {
                "name": "旧规则", "description": "保留配置", "rule_type": "judge",
                "field_defs": ["rule_version"], "require_field_name": True,
                "system_prompt": "原系统提示 ", "prompt_template": "原模板 {rule_version}",
                "output_schema": None,
            }
            # Legacy reserved keys survive startup; runtime use performs checks.
            assert version.config["field_defs"] == ["rule_version"]
            history = db.get(CompareHistory, 91)
            assert history is not None and history.result is True
            assert history.rule_name == "更早规则名" and history.project_key == "past_project"
            assert history.rule_version is None and history.version_name is None
            assert history.rule_config_snapshot is None and history.requested_version is None
            assert history.raw_request == {"rule_id": "LEGACY"}

            repo_rules.update(db, rule, {
                "id": "LEGACY", "field_defs": ["left", "right"],
                "prompt_template": "V2 {left} {right}",
            })
            db.commit()
            assert rule.latest_version == 2 and rule.version_seq == 2
            assert (rule.id, rule.project_id, rule.sort_order) == (41, 7, 19)

        bootstrap.ensure_tables(engine)
        with Session(engine) as db:
            versions = db.scalars(select(RuleVersion).where(RuleVersion.rule_pk == 41).order_by(RuleVersion.version)).all()
            assert [version.version for version in versions] == [1, 2]
            assert versions[0].config["field_defs"] == ["rule_version"]
            assert versions[1].config["prompt_template"] == "V2 {left} {right}"
            assert db.get(CompareHistory, 91).rule_version is None
    finally:
        engine.dispose()


def test_parallel_startup_backfills_v1_once_with_independent_sqlite_engines(tmp_path):
    url = f"sqlite:///{(tmp_path / 'parallel-backfill.sqlite3').as_posix()}"
    initial = create_engine(url)
    try:
        Base.metadata.create_all(initial)
        # Core insert represents an interrupted startup with schema upgraded but
        # no legacy snapshot yet. It deliberately bypasses the ORM after_insert.
        with initial.begin() as connection:
            connection.execute(Rule.__table__.insert().values(
                id=61, rule_id="PARALLEL", prompt_template="旧配置 {field_a}",
                sort_order=8,
            ))
        ready = Barrier(2)

        def _migrate(_index):
            independent = create_engine(url, connect_args={"timeout": 10})
            try:
                ready.wait(timeout=10)
                migrate_schema(independent)
            finally:
                independent.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(_migrate, range(2)))
        with Session(initial) as db:
            versions = db.scalars(select(RuleVersion).where(RuleVersion.rule_pk == 61)).all()
            assert len(versions) == 1 and versions[0].version == 1
            assert versions[0].config["prompt_template"] == "旧配置 {field_a}"
            rule = db.get(Rule, 61)
            assert rule.latest_version == 1 and rule.version_seq == 1
            assert rule.default_version is None and rule.sort_order == 8
    finally:
        initial.dispose()
