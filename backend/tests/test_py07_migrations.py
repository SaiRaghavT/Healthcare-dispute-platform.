"""Alembic checks use injected isolated SQLite or credential-free offline PG DDL."""
from io import StringIO

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.modules.payer_preidr.models import Dispute


def test_alembic_upgrade_check_downgrade_preserves_existing_dispute_table(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'migration.sqlite').as_posix()}",
                           execution_options={"schema_translate_map": {"pre_idr_payer": None}})
    with engine.begin() as connection:
        Dispute.__table__.create(connection)
        config = Config("backend/alembic.ini")
        config.attributes["connection"] = connection
        def columns():
            return [{**column, "type": str(column["type"])} for column in inspect(connection).get_columns("disputes")]
        before_columns = columns()
        command.upgrade(config, "head")
        assert len([name for name in inspect(connection).get_table_names() if name.startswith("py07_")]) == 9
        assert connection.scalar(text("SELECT version_num FROM py07_alembic_version")) == "20261118_01_py07"
        command.check(config)
        assert columns() == before_columns
        command.downgrade(config, "base")
        assert inspect(connection).get_table_names() == ["disputes", "py07_alembic_version"]
        assert connection.scalar(text("SELECT count(*) FROM py07_alembic_version")) == 0
        command.upgrade(config, "head")
        command.check(config)
    engine.dispose()


def test_postgres_upgrade_and_downgrade_compile_offline_without_credentials():
    output = StringIO()
    config = Config("backend/alembic.ini", output_buffer=output)
    config.set_main_option("sqlalchemy.url", "postgresql+psycopg://")
    command.upgrade(config, "head", sql=True)
    script = output.getvalue()
    assert "CREATE TABLE pre_idr_payer.py07_assessments" in script
    assert "CREATE TABLE pre_idr_payer.py07_review_revisions" in script
    assert "REFERENCES pre_idr_payer.disputes" in script
    assert "BEFORE UPDATE OR DELETE" in script
    assert "py07_immutable_row" in script
    assert "CREATE TABLE pre_idr_payer.disputes" not in script
    output.seek(0)
    output.truncate(0)
    command.downgrade(config, "20261118_01_py07:base", sql=True)
    assert "DROP TABLE pre_idr_payer.py07_assessments" in output.getvalue()
    assert "DROP FUNCTION pre_idr_payer.py07_immutable_row" in output.getvalue()
    assert "DROP TABLE pre_idr_payer.disputes" not in output.getvalue()
