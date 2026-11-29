"""Bring the ledger schema to the latest Alembic revision. This is the only
way tables are created: start.bat, the Docker command, create_app and the
autopilot CLI all call upgrade_schema.

    python -m backend.app.db.migrate      # from the project root; exit 1 on failure

A database whose tables were made by SQLAlchemy's create_all before Alembic
ever ran has the tables but no revision in alembic_version, so `alembic
upgrade head` would replay the initial migration and fail on CREATE TABLE.
upgrade_schema recognises that case. It builds the schema of every revision,
newest first, in a throwaway in-memory database, and stamps the newest
revision whose tables, columns, keys and indexes the database matches exactly
(no DDL), then upgrades from there. When no revision matches it refuses
rather than guess, and says how the tables differ from the latest revision.
"""
import sys
import traceback
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
INITIAL_REVISION = "e5a3928d4274"


class SchemaMismatch(RuntimeError):
    """The tables exist without a revision and match no revision's schema."""


@dataclass
class MigrationResult:
    action: str               # created | adopted | upgraded | current
    before: str | None        # revision recorded before (None: no record)
    after: str | None         # revision recorded after
    adopted_at: str | None = None   # the revision a create_all database was stamped with


def alembic_config(connection=None) -> Config:
    config = Config(str(ALEMBIC_INI))
    if connection is not None:
        config.attributes["connection"] = connection   # env.py migrates this connection
    return config


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def revisions_oldest_first() -> list:
    script = ScriptDirectory.from_config(alembic_config())
    return [r.revision for r in reversed(list(script.walk_revisions("base", "heads")))]


def current_revision(connection) -> str | None:
    """The recorded revision; None when alembic_version is missing or empty."""
    return MigrationContext.configure(connection).get_current_revision()


def _coarse_type(column_type):
    """A type description that survives reflection on both SQLite and PostgreSQL."""
    try:
        kind = column_type.python_type.__name__
    except NotImplementedError:
        kind = type(column_type).__name__.lower()
    return kind, getattr(column_type, "length", None)


def schema_signature(connection, tables) -> dict:
    """Columns, keys and indexes of the given tables, as comparable plain data."""
    inspector = inspect(connection)
    signature = {}
    for table in sorted(tables):
        pk = inspector.get_pk_constraint(table)
        signature[table] = {
            "columns": {c["name"]: (_coarse_type(c["type"]), bool(c["nullable"]))
                        for c in inspector.get_columns(table)},
            "primary_key": tuple(pk["constrained_columns"]),
            "foreign_keys": sorted((tuple(fk["constrained_columns"]), fk["referred_table"],
                                    tuple(fk["referred_columns"])) for fk in inspector.get_foreign_keys(table)),
            "unique": sorted(tuple(u["column_names"]) for u in inspector.get_unique_constraints(table)),
            # PostgreSQL also lists the index behind each unique constraint; those are covered above.
            "indexes": sorted((i["name"], tuple(i["column_names"]), bool(i["unique"]))
                              for i in inspector.get_indexes(table) if not i.get("duplicates_constraint")),
        }
    return signature


@lru_cache(maxsize=1)
def revision_signatures() -> tuple:
    """((revision, signature), ...) oldest first: the schema each revision produces, built step by
    step in one throwaway in-memory database."""
    engine = create_engine("sqlite://")
    out = []
    try:
        with engine.begin() as connection:
            for revision in revisions_oldest_first():
                command.upgrade(alembic_config(connection), revision)
                tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
                out.append((revision, schema_signature(connection, tables)))
    finally:
        engine.dispose()
    return tuple(out)


def initial_signature() -> dict:
    return dict(revision_signatures())[INITIAL_REVISION]


def _describe_difference(expected: dict, actual: dict) -> str:
    notes = []
    missing = sorted(set(expected) - set(actual))
    if missing:
        notes.append("缺少表 " + ", ".join(missing))
    for table in sorted(set(expected) & set(actual)):
        for part in ("columns", "primary_key", "foreign_keys", "unique", "indexes"):
            if expected[table][part] != actual[table][part]:
                if part == "columns":
                    want, have = expected[table]["columns"], actual[table]["columns"]
                    extra = sorted(set(have) - set(want))
                    absent = sorted(set(want) - set(have))
                    changed = sorted(n for n in set(want) & set(have) if want[n] != have[n])
                    detail = "; ".join(f"{label} {', '.join(names)}" for label, names in
                                       (("多出列", extra), ("缺少列", absent), ("类型或可空不同", changed)) if names)
                    notes.append(f"{table}: {detail}")
                else:
                    notes.append(f"{table}: {part} 不同")
    return "；".join(notes) or "结构不同"


def matching_revision(connection, existing) -> str | None:
    """The newest revision whose whole schema the existing tables match exactly."""
    for revision, expected in reversed(revision_signatures()):
        if set(expected) <= existing and schema_signature(connection, set(expected)) == expected:
            return revision
    return None


def upgrade_schema(engine) -> MigrationResult:
    """Adopt a create_all database if needed, then upgrade to head."""
    with engine.connect() as connection:
        before = current_revision(connection)
        existing = set(inspect(connection).get_table_names()) - {"alembic_version"}
    known = {t for _, signature in revision_signatures() for t in signature}

    adopted_at = None
    if before is None and existing & known:
        with engine.connect() as connection:
            adopted_at = matching_revision(connection, existing)
            if adopted_at is None:
                latest = revision_signatures()[-1][1]
                actual = schema_signature(connection, existing & set(latest))
        if adopted_at is None:
            raise SchemaMismatch(
                "数据库里已有台账表但没有 Alembic 版本记录，且结构与任何一个迁移版本都不一致"
                f"（与最新版本 {head_revision()} 相比：{_describe_difference(latest, actual)}）。"
                "没有自动标记版本；请先备份数据库再人工处理。")
        # Its own transaction: the stamp is true whether or not the upgrade below succeeds.
        with engine.begin() as connection:
            command.stamp(alembic_config(connection), adopted_at)

    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    with engine.connect() as connection:
        after = current_revision(connection)

    if adopted_at:
        action = "adopted"
    elif before is None:
        action = "created"
    elif before != after:
        action = "upgraded"
    else:
        action = "current"
    return MigrationResult(action, before, after, adopted_at)


MESSAGES = {
    "created": "新数据库：已按迁移建表，版本 {after}。",
    "adopted": "已有表但没有版本记录，结构与迁移版本 {adopted_at} 一致：已标记为该版本，并升级到 {after}。",
    "upgraded": "已从 {before} 升级到 {after}。",
    "current": "已是最新版本 {after}。",
}


def main(argv=None):
    from ..core.config import Settings
    from .session import make_engine

    settings = Settings()
    engine = make_engine(settings.database_url)
    try:
        result = upgrade_schema(engine)
    except SchemaMismatch as exc:
        print(f"[!] 数据库迁移失败：{exc}", file=sys.stderr)
        return 1
    except Exception:
        print("[!] 数据库迁移失败：", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        engine.dispose()
    print("   " + MESSAGES[result.action].format(before=result.before, after=result.after,
                                                  adopted_at=result.adopted_at))
    return 0


if __name__ == "__main__":
    sys.exit(main())
