"""Start-up migrations: fresh databases, databases made by create_all before
Alembic ran (at any revision's schema), and databases Alembic already manages.
Every test works on its own temporary SQLite file."""
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from sqlalchemy import inspect, text

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from alembic import command  # noqa: E402
from backend.app.db import migrate  # noqa: E402
from backend.app.db.migrate import (INITIAL_REVISION, SchemaMismatch, alembic_config,  # noqa: E402
                                    current_revision, head_revision, upgrade_schema)
from backend.app.db.models import Base  # noqa: E402
from backend.app.db.session import make_engine  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
LEDGER = {"jobs", "screenings", "rag_runs", "tasks", "resume_applications", "run_summary_cache"}

INSERT_JOB = text(
    "INSERT INTO jobs (source, external_id, title, company, url, location, work_type, listed_at, first_seen,"
    " last_seen, jd_sha256, jd_path, status, note) VALUES ('seek', '1', 'Junior Dev', 'Acme', 'u', 'Perth',"
    " 'Full time', '', '2026-09-20 00:00:00', '2026-09-20 00:00:00', 'x', 'p', 'new', '')")

ADD_COLUMN_REVISION = '''"""add jobs.fit_note

Revision ID: f00000000001
Revises: a20261126
"""
from alembic import op
import sqlalchemy as sa

revision = "f00000000001"
down_revision = "a20261126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.add_column(sa.Column("fit_note", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_column("fit_note")
'''


class MigrationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.url = f"sqlite:///{(Path(self.tmp.name) / 'ledger.sqlite').as_posix()}"
        self.engine = make_engine(self.url)
        self.addCleanup(self.engine.dispose)   # runs before the directory is removed

    def revision(self):
        with self.engine.connect() as connection:
            return current_revision(connection)

    def tables(self):
        return set(inspect(self.engine).get_table_names())

    def create_all_with_empty_version_table(self):
        """The live ledger's state on 2026-11-29: create_all made every table (and start-up added
        the later indexes), and a failed `alembic upgrade head` left an empty alembic_version."""
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
            connection.execute(INSERT_JOB)


class UpgradeSchemaTests(MigrationTestCase):
    def test_fresh_database_is_created_by_the_migrations(self):
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.before, result.after), ("created", None, head_revision()))
        self.assertLessEqual(LEDGER | {"alembic_version"}, self.tables())
        self.assertEqual(upgrade_schema(self.engine).action, "current")

    def test_the_models_match_the_latest_migration(self):
        # Adoption relies on this: create_all with today's models produces the head revision's schema.
        Base.metadata.create_all(self.engine)
        with self.engine.connect() as connection:
            self.assertEqual(migrate.matching_revision(connection, self.tables()), head_revision())

    def test_create_all_database_is_stamped_at_head(self):
        self.create_all_with_empty_version_table()
        self.assertIsNone(self.revision())
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.adopted_at, result.after), ("adopted", head_revision(), head_revision()))
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT title FROM jobs")).scalar_one(), "Junior Dev")
        self.assertEqual(upgrade_schema(self.engine).action, "current")

    def test_an_initial_schema_ledger_is_stamped_there_and_upgraded(self):
        # Tables as the first migration made them, without a version record.
        with self.engine.begin() as connection:
            command.upgrade(alembic_config(connection), INITIAL_REVISION)
            connection.execute(text("DELETE FROM alembic_version"))
            connection.execute(INSERT_JOB)
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.adopted_at, result.after), ("adopted", INITIAL_REVISION, head_revision()))
        self.assertLessEqual(LEDGER, self.tables())
        indexes = {i["name"] for i in inspect(self.engine).get_indexes("jobs")}
        self.assertIn("ix_jobs_last_seen", indexes)

    def test_already_stamped_database_is_left_alone(self):
        with self.engine.begin() as connection:
            command.upgrade(alembic_config(connection), "head")
            connection.execute(INSERT_JOB)
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.before, result.after), ("current", head_revision(), head_revision()))
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM jobs")).scalar_one(), 1)

    def test_tables_that_match_no_revision_are_not_stamped(self):
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(text("ALTER TABLE jobs ADD COLUMN surprise TEXT"))
        with self.assertRaises(SchemaMismatch) as caught:
            upgrade_schema(self.engine)
        self.assertIn("jobs: 多出列 surprise", str(caught.exception))
        self.assertIsNone(self.revision())

    def test_partial_ledger_is_not_stamped(self):
        Base.metadata.tables["jobs"].create(self.engine)
        with self.assertRaises(SchemaMismatch) as caught:
            upgrade_schema(self.engine)
        self.assertIn("缺少表", str(caught.exception))
        self.assertEqual(self.tables(), {"jobs"})


class LaterMigrationTests(MigrationTestCase):
    """The point of the fix: a column added by a later migration reaches a
    database that create_all made before Alembic ran."""

    def setUp(self):
        super().setUp()
        scripts = Path(self.tmp.name) / "alembic"
        shutil.copytree(BACKEND / "alembic", scripts, ignore=shutil.ignore_patterns("__pycache__"))
        (scripts / "versions" / "f00000000001_add_fit_note.py").write_text(ADD_COLUMN_REVISION, encoding="utf-8")
        ini = Path(self.tmp.name) / "alembic.ini"
        ini.write_text(f"[alembic]\nscript_location = {scripts.as_posix()}\n"
                       f"prepend_sys_path = {BACKEND.parent.as_posix()}\npath_separator = os\n", encoding="utf-8")
        patcher = mock.patch.object(migrate, "ALEMBIC_INI", ini)
        patcher.start()
        self.addCleanup(patcher.stop)
        migrate.revision_signatures.cache_clear()
        self.addCleanup(migrate.revision_signatures.cache_clear)

    def test_create_all_database_receives_the_new_column(self):
        self.create_all_with_empty_version_table()
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.adopted_at, result.after), ("adopted", "a20261126", "f00000000001"))
        columns = {c["name"] for c in inspect(self.engine).get_columns("jobs")}
        self.assertIn("fit_note", columns)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT title, fit_note FROM jobs")).one(), ("Junior Dev", ""))

    def test_stamped_database_is_upgraded(self):
        with self.engine.begin() as connection:
            command.upgrade(alembic_config(connection), INITIAL_REVISION)
        result = upgrade_schema(self.engine)
        self.assertEqual((result.action, result.before, result.after),
                         ("upgraded", INITIAL_REVISION, "f00000000001"))


class CommandLineTests(MigrationTestCase):
    """start.bat relies on the exit code and on the printed outcome."""

    def run_main(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"RAG_DATABASE_URL": self.url}), redirect_stdout(out), redirect_stderr(err):
            code = migrate.main([])
        return code, out.getvalue(), err.getvalue()

    def test_fresh_database_reports_created(self):
        self.engine.dispose()
        code, out, err = self.run_main()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("新数据库", out)

    def test_adoption_names_the_revision(self):
        self.create_all_with_empty_version_table()
        self.engine.dispose()
        code, out, err = self.run_main()
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"迁移版本 {head_revision()} 一致", out)

    def test_mismatch_exits_with_one_and_explains(self):
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(text("ALTER TABLE jobs ADD COLUMN surprise TEXT"))
        self.engine.dispose()
        code, out, err = self.run_main()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("数据库迁移失败", err)
        self.assertIn("surprise", err)


if __name__ == "__main__":
    unittest.main()
