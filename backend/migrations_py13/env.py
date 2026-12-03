"""PY-13-only Alembic chain; live PostgreSQL execution is reserved for verified isolated Stage 5C runs."""
from __future__ import annotations

from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py13_persistence_models import PY13Base

config = context.config


def _verification_metadata(*, sqlite: bool) -> MetaData:
    metadata = MetaData()
    for base in (CanonicalBase, PY13Base):
        for table in base.metadata.sorted_tables:
            if sqlite:
                table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *_args: BLANK_SCHEMA)
            else:
                table.to_metadata(metadata)
    return metadata


def run(connection=None) -> None:
    metadata = PY13Base.metadata if connection is None else _verification_metadata(sqlite=connection.dialect.name == "sqlite")
    owned = {table.name for table in PY13Base.metadata.tables.values()}

    def include(obj, name, kind, _reflected, _compare_to):
        return kind != "table" or (name in owned and obj.schema in {None, "pre_idr_payer"})

    context.configure(
        connection=connection,
        url="postgresql+psycopg://" if connection is None else None,
        target_metadata=metadata,
        include_schemas=True,
        include_object=include,
        version_table="py13_alembic_version",
        literal_binds=connection is None,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run()
else:
    supplied = config.attributes.get("connection")
    if supplied is None:
        raise RuntimeError("injected isolated SQLite connection or verified Stage 5C PostgreSQL path required")
    if supplied.dialect.name != "sqlite":
        raise RuntimeError("online PostgreSQL PY-13 migrations are reserved for isolated Stage 5C verification")
    from app.modules.payer_preidr.py13_grant_audit import register_sqlite_grant_audit

    register_sqlite_grant_audit(supplied)
    run(supplied)
