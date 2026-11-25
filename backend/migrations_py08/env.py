"""PY-08-only migration chain. Online execution requires an injected connection."""
from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py08_persistence_models import PY08Base

config = context.config


def run(connection=None):
    metadata = PY08Base.metadata
    if connection is not None:
        metadata = MetaData()
        sqlite = connection.dialect.name == "sqlite"
        for table in CanonicalBase.metadata.sorted_tables:
            table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *args: BLANK_SCHEMA)
        for table in PY08Base.metadata.sorted_tables:
            table.to_metadata(metadata, schema=None if sqlite else "pre_idr_payer",
                referred_schema_fn=lambda *args: BLANK_SCHEMA if sqlite or args[-1] == "public" else None)
    owned = {table.name for table in PY08Base.metadata.tables.values()}
    def include(obj, name, kind, reflected, compare_to):
        return kind != "table" or name in owned and obj.schema in {None, "pre_idr_payer"}
    context.configure(connection=connection, url="postgresql+psycopg://" if connection is None else None,
        target_metadata=metadata, include_schemas=True, include_object=include,
        version_table="py08_alembic_version", literal_binds=connection is None, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run()
else:
    supplied = config.attributes.get("connection")
    if supplied is None or supplied.engine.url.database == "healthcare_dispute_db_1":
        raise RuntimeError("PY-08 migration requires an explicitly injected isolated test connection; no shared fallback.")
    run(supplied)
