"""两个独立 SQLite 会话同时写相同 revision，只允许一个提交。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import repo_rule_versions, repo_rules
from app.db.models import Base, RuleVersion


def test_concurrent_append_with_same_revision_has_one_winner_and_no_partial_version(tmp_path):
    # File SQLite intentionally gives each thread an independent connection.
    # No network database, developer config, or application startup is involved.
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'version-race.sqlite3').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as db:
            rule = repo_rules.create(db, {"id": "RACE", "prompt_template": "V1 {field_a}"})
            db.commit()
            revision = repo_rule_versions.revision_token(rule)
            rule_pk = rule.id

        ready = Barrier(2)

        def _write(label):
            with Session(engine, expire_on_commit=False) as db:
                row = repo_rules.get_by_rule_id(db, "RACE")
                assert row is not None
                ready.wait(timeout=10)
                try:
                    repo_rules.update(
                        db, row, {"id": "RACE", "prompt_template": label + " {field_a}"},
                        expected_revision=revision,
                    )
                    db.commit()
                    return 200, label
                except repo_rule_versions.VersionError as error:
                    db.rollback()
                    return error.status_code, label

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_write, ["writer A", "writer B"]))

        assert sorted(status for status, _ in outcomes) == [200, 409]
        winner = next(label for status, label in outcomes if status == 200)
        with Session(engine) as db:
            row = repo_rules.get_by_rule_id(db, "RACE")
            assert row is not None
            assert row.latest_version == 2 and row.version_seq == 2
            assert row.prompt_template == winner + " {field_a}"
            versions = db.scalars(
                select(RuleVersion).where(RuleVersion.rule_pk == rule_pk).order_by(RuleVersion.version)
            ).all()
            assert [version.version for version in versions] == [1, 2]
            assert versions[1].config["prompt_template"] == winner + " {field_a}"
    finally:
        engine.dispose()
