from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "backend"
    / "migrations"
    / "versions"
    / "20261114_0007_analysis_execute_permission.py"
)


def _load_migration():
    spec = spec_from_file_location("analysis_execute_permission_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _capture_sql(monkeypatch, operation):
    migration = _load_migration()
    statements = []
    monkeypatch.setattr(migration.op, "execute", statements.append)
    operation(migration)
    return "\n".join(str(statement) for statement in statements)


def test_migration_is_chained_after_human_auth_foundation():
    migration = _load_migration()
    assert migration.revision == "20261114_0007"
    assert migration.down_revision == "20261113_0006"


def test_upgrade_seeds_only_analysis_execute_for_global_provider(monkeypatch):
    sql = _capture_sql(monkeypatch, lambda migration: migration.upgrade())

    assert "'analysis:execute'" in sql
    assert "'A02 claim analysis execution permission.'" in sql
    assert "ON CONFLICT (code) DO NOTHING" in sql
    assert "WHERE code = 'PROVIDER'" in sql
    assert "ON CONFLICT DO NOTHING" in sql
    assert "revoked_at IS NULL" in sql
    assert "analysis:view" not in sql
    assert "'ADMIN'" not in sql


def test_downgrade_deletes_only_migration_owned_rows_and_preserves_referenced_permission(
    monkeypatch,
):
    migration = _load_migration()
    sql = _capture_sql(monkeypatch, lambda loaded: loaded.downgrade())

    assert migration._ROLE_PERMISSION_ID in sql
    assert migration._PERMISSION_ID in sql
    assert "WHERE role_permission_id =" in sql
    assert "WHERE p.permission_id =" in sql
    assert "NOT EXISTS" in sql
    assert "FROM public.app_role_permission rp" in sql
    assert "WHERE code = 'PROVIDER'" in sql
    assert "analysis:view" not in sql
