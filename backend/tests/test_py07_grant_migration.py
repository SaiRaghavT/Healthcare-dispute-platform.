"""New audit migration is additive, reversible and independent of assessments."""
from pathlib import Path
import hashlib
from io import StringIO

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase


def test_new_grant_audit_upgrade_downgrade_and_model_drift(tmp_path):
    engine=create_engine(f"sqlite:///{(tmp_path/'authz.sqlite').as_posix()}",
        execution_options={"schema_translate_map":{"public":None,"pre_idr_payer":None}})
    with engine.begin() as c:
        CanonicalBase.metadata.create_all(c)
        cfg=Config("backend/alembic_py07_canonical.ini");cfg.attributes["connection"]=c
        command.upgrade(cfg,"20261120_01_py07_canonical")
        before=set(inspect(c).get_table_names())
        command.upgrade(cfg,"head")
        assert set(inspect(c).get_table_names())==before|{"py07_grant_audit_events"}
        command.check(cfg)
        assert all(fk["referred_table"]!="py07_assessments" for fk in inspect(c).get_foreign_keys("py07_grant_audit_events"))
        command.downgrade(cfg,"20261120_01_py07_canonical")
        assert set(inspect(c).get_table_names())==before
        command.upgrade(cfg,"head");command.check(cfg)
    engine.dispose()


def test_frozen_canonical_revision_remains_unchanged():
    path=Path("backend/migrations_py07_canonical/versions/20261120_01_py07_canonical.py")
    assert hashlib.sha256(path.read_bytes()).hexdigest()=="2b29587dddd6ab6c868685791d7a925347420aeb7eaa0d43031c6a36c51b548e"


def test_grant_audit_postgresql_migration_compiles_without_connection():
    output=StringIO();cfg=Config("backend/alembic_py07_canonical.ini",output_buffer=output)
    cfg.set_main_option("sqlalchemy.url","postgresql+psycopg://")
    command.upgrade(cfg,"20261120_01_py07_canonical:20261124_01_py07_authz",sql=True)
    sql=output.getvalue()
    assert "CREATE TABLE pre_idr_payer.py07_grant_audit_events" in sql
    assert "CREATE TRIGGER py07_grant_audit_events_immutable" in sql
    assert "CREATE TABLE public." not in sql and "ALTER TABLE public." not in sql
