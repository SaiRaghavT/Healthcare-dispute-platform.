"""Formal SQLAlchemy ORM vs PostgreSQL live DDL parity verification tests (Agent A02 Phase 3)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import Boolean, Double, Integer, Numeric, String, Text, DateTime, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CheckConstraint, ForeignKeyConstraint, Index
from sqlalchemy import text

from backend.app.modules.provider_preidr.models import ClaimAnalysis, ClaimLineAnalysis
from sqlalchemy.engine import Engine
from tests.support.postgres_isolation import create_verified_test_engine
from tests.support.a02_db_bootstrap import bootstrap_legacy_app_user
from tests.unit.provider_preidr.test_a02_api import _bootstrap_isolated_a01_tables


@pytest.fixture(scope="module")
def test_engine() -> Generator[Engine, None, None]:
    from tests.support.postgres_isolation import test_schema_mode
    mode = test_schema_mode()
    suite = "a02_api" if mode == "existing-rollback" else "a02_ddl_parity"
    engine = create_verified_test_engine(suite)
    try:
        if mode != "existing-rollback":
            with engine.begin() as connection:
                _bootstrap_isolated_a01_tables(connection)
                bootstrap_legacy_app_user(connection)
            cfg_path = Path(__file__).resolve().parents[3] / "alembic.ini"
            with engine.connect() as connection:
                cfg = AlembicConfig(str(cfg_path))
                cfg.attributes["connection"] = connection
                alembic_command.upgrade(cfg, "head")
                connection.commit()
        yield engine
    finally:
        engine.dispose()


def _orm_pg_type_string(col_type: object) -> str:
    """Map SQLAlchemy column type objects to PostgreSQL catalog format_type() strings."""
    if isinstance(col_type, Uuid):
        return "uuid"
    if isinstance(col_type, Integer):
        return "integer"
    if isinstance(col_type, Boolean):
        return "boolean"
    if isinstance(col_type, Text):
        return "text"
    if isinstance(col_type, Double):
        return "double precision"
    if isinstance(col_type, JSONB):
        return "jsonb"
    if isinstance(col_type, DateTime):
        return "timestamp with time zone" if col_type.timezone else "timestamp without time zone"
    if isinstance(col_type, String):
        return f"character varying({col_type.length})" if col_type.length else "character varying"
    if isinstance(col_type, Numeric):
        return f"numeric({col_type.precision},{col_type.scale})"
    raise AssertionError(f"Unsupported SQLAlchemy column type in parity check: {col_type!r}")


@pytest.mark.parametrize("model_cls", [ClaimAnalysis, ClaimLineAnalysis])
def test_orm_to_live_postgres_columns_nullability_and_defaults_parity(model_cls, test_engine: Engine) -> None:
    """Verify exact 1:1 parity of columns, data types, nullability, and server defaults."""
    table = model_cls.__table__
    with test_engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT a.attname,
                       pg_catalog.format_type(a.atttypid, a.atttypmod) AS pg_type,
                       a.attnotnull AS not_null,
                       pg_get_expr(d.adbin, d.adrelid) AS default_expr
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE n.nspname = 'public'
                  AND c.relname = :table_name
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                ORDER BY a.attnum
                """
            ),
            {"table_name": table.name},
        ).fetchall()

    db_cols = {
        r.attname: {
            "type": r.pg_type,
            "not_null": bool(r.not_null),
            "default": r.default_expr,
        }
        for r in rows
    }
    orm_cols = list(table.columns)
    assert [c.name for c in orm_cols] == list(db_cols.keys())

    for col in orm_cols:
        db_col = db_cols[col.name]
        assert _orm_pg_type_string(col.type) == db_col["type"], (
            f"{table.name}.{col.name} type mismatch: ORM={_orm_pg_type_string(col.type)} vs DB={db_col['type']}"
        )
        assert (not col.nullable) == db_col["not_null"], (
            f"{table.name}.{col.name} nullability mismatch"
        )
        if col.server_default is not None:
            assert db_col["default"] is not None, f"{table.name}.{col.name} missing DB server default"
        else:
            assert db_col["default"] is None, f"{table.name}.{col.name} unexpected DB server default"


@pytest.mark.parametrize("model_cls", [ClaimAnalysis, ClaimLineAnalysis])
def test_orm_to_live_postgres_constraints_and_indexes_parity(model_cls, test_engine: Engine) -> None:
    """Verify exact 1:1 parity of CHECK constraints, FOREIGN KEYs, PRIMARY KEY, and INDEXes."""
    table = model_cls.__table__
    orm_checks = {
        c.name for c in table.constraints if isinstance(c, CheckConstraint) and c.name is not None
    }
    orm_fks = {
        c.name: (
            [el.parent.name for el in c.elements],
            c.referred_table.name,
            [el.column.name for el in c.elements],
            c.ondelete,
        )
        for c in table.constraints
        if isinstance(c, ForeignKeyConstraint) and c.name is not None
    }
    orm_indexes = {
        idx.name: bool(idx.unique) for idx in table.indexes if isinstance(idx, Index) and idx.name is not None
    }

    with test_engine.connect() as conn:
        db_checks = {
            r[0]
            for r in conn.execute(
                text(
                    """
                    SELECT con.conname
                    FROM pg_constraint con
                    JOIN pg_class c ON c.oid = con.conrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relname = :t AND con.contype = 'c'
                    """
                ),
                {"t": table.name},
            ).fetchall()
        }
        db_fks = conn.execute(
            text(
                """
                SELECT con.conname, pg_get_constraintdef(con.oid) AS defn
                FROM pg_constraint con
                JOIN pg_class c ON c.oid = con.conrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = :t AND con.contype = 'f'
                """
            ),
            {"t": table.name},
        ).fetchall()
        db_indexes = {
            r[0]: bool(r[1])
            for r in conn.execute(
                text(
                    """
                    SELECT i.relname, ix.indisunique
                    FROM pg_index ix
                    JOIN pg_class t ON t.oid = ix.indrelid
                    JOIN pg_class i ON i.oid = ix.indexrelid
                    JOIN pg_namespace n ON n.oid = t.relnamespace
                    WHERE n.nspname = 'public' AND t.relname = :t AND NOT ix.indisprimary
                    """
                ),
                {"t": table.name},
            ).fetchall()
        }

    assert orm_checks == db_checks
    assert set(orm_fks.keys()) == {r.conname for r in db_fks}
    for r in db_fks:
        local_cols, ref_table, remote_cols, ondelete = orm_fks[r.conname]
        assert f"REFERENCES {ref_table}(" in r.defn
        assert f"ON DELETE {ondelete}" in r.defn
        for lc in local_cols:
            assert lc in r.defn
        for rc in remote_cols:
            assert rc in r.defn
    assert orm_indexes == db_indexes


def test_a02_triggers_functions_ownership_and_grants_deployed(test_engine: Engine) -> None:
    """Verify v3.6 triggers, SECURITY DEFINER hardening, table ownership, and RBAC grants."""
    expected_triggers = {
        ("claim_analysis", "trg_validate_claim_analysis_snapshot"): "fn_validate_claim_analysis_snapshot",
        ("claim_analysis", "trg_prevent_claim_analysis_mutation"): "fn_prevent_claim_analysis_mutation",
        ("claim_analysis", "trg_prevent_claim_analysis_deletion"): "fn_prevent_claim_analysis_deletion",
        ("claim_analysis", "trg_enforce_completed_analysis_line_count"): "fn_enforce_completed_analysis_line_count",
        ("claim_analysis", "trg_prevent_claim_analysis_truncate"): "fn_prevent_claim_analysis_truncate",
        ("claim_line_analysis", "trg_validate_claim_line_analysis_parent"): "fn_validate_claim_line_analysis_parent",
        ("claim_line_analysis", "trg_prevent_claim_line_mutation"): "fn_prevent_claim_line_mutation",
        ("claim_line_analysis", "trg_prevent_claim_line_analysis_truncate"): "fn_prevent_claim_analysis_truncate",
        ("claim_intake_line", "trg_prevent_claim_intake_line_reassignment"): "fn_prevent_referenced_source_line_reassignment",
        ("dispute_line_item", "trg_prevent_dispute_line_reassignment"): "fn_prevent_referenced_source_line_reassignment",
    }

    with test_engine.connect() as conn:
        trig_rows = conn.execute(
            text(
                """
                SELECT c.relname, t.tgname, p.proname, p.prosecdef, p.proconfig
                FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_proc p ON p.oid = t.tgfoid
                WHERE n.nspname = 'public' AND NOT t.tgisinternal
                  AND c.relname IN ('claim_analysis', 'claim_line_analysis', 'claim_intake_line', 'dispute_line_item')
                """
            )
        ).fetchall()

        found = {(r.relname, r.tgname): (r.proname, r.prosecdef, r.proconfig) for r in trig_rows}
        for key, fn_name in expected_triggers.items():
            assert key in found, f"Missing expected trigger {key}"
            assert found[key][0] == fn_name
            if fn_name == "fn_prevent_referenced_source_line_reassignment":
                assert found[key][1] is True
                assert found[key][2] == ["search_path=pg_catalog, pg_temp"]

        owners = dict(
            conn.execute(
                text(
                    """
                    SELECT c.relname, pg_get_userbyid(c.relowner)
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relname IN ('claim_analysis', 'claim_line_analysis')
                    """
                )
            ).fetchall()
        )
        assert owners == {
            "claim_analysis": "preidr_admin",
            "claim_line_analysis": "preidr_admin",
        }

        privs = conn.execute(
            text(
                """
                SELECT grantee, table_name, privilege_type
                FROM information_schema.table_privileges
                WHERE table_schema = 'public'
                  AND table_name IN ('claim_analysis', 'claim_line_analysis')
                """
            )
        ).fetchall()
        by_grantee: dict[tuple[str, str], set[str]] = {}
        for r in privs:
            by_grantee.setdefault((r.grantee, r.table_name), set()).add(r.privilege_type)

        assert by_grantee[("role_preidr_engine", "claim_analysis")] == {"SELECT", "INSERT"}
        assert by_grantee[("role_preidr_engine", "claim_line_analysis")] == {"SELECT", "INSERT"}
        assert by_grantee[("role_analyst", "claim_analysis")] == {"SELECT"}
        assert by_grantee[("role_analyst", "claim_line_analysis")] == {"SELECT"}
        assert by_grantee[("role_app_readonly", "claim_analysis")] == {"SELECT"}
        assert by_grantee[("role_app_readonly", "claim_line_analysis")] == {"SELECT"}
        assert ("PUBLIC", "claim_analysis") not in by_grantee
        assert ("PUBLIC", "claim_line_analysis") not in by_grantee

        col_updates = {
            r.column_name
            for r in conn.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.column_privileges
                    WHERE table_schema = 'public'
                      AND table_name = 'claim_analysis'
                      AND grantee = 'role_preidr_engine'
                      AND privilege_type = 'UPDATE'
                    """
                )
            ).fetchall()
        }
        assert col_updates == {"is_latest"}
