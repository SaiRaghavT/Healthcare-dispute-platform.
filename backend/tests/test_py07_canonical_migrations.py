"""Independent canonical baseline: isolated SQLite plus a temporary PG cluster."""
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
import os
import socket
import subprocess
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text, select, func
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalBase, CanonicalOrganization, CanonicalDispute, CanonicalClaim, CanonicalLine,
)
from app.modules.payer_preidr.py07_persistence_models import PY07Assessment, PY07AccessGrant
from app.modules.payer_preidr.py07_api_schemas import ExecuteAssessmentBody
from app.modules.payer_preidr.py07_persistence_service import execute_assessment, create_review


def config(connection=None, output=None):
    result = Config("backend/alembic_py07_canonical.ini", output_buffer=output)
    if connection is not None:
        result.attributes["connection"] = connection
    return result


def sqlite_engine(tmp_path):
    return create_engine(f"sqlite+pysqlite:///{(tmp_path / 'canonical.sqlite').as_posix()}",
        execution_options={"schema_translate_map": {"public": None, "pre_idr_payer": None}})


def test_canonical_upgrade_drift_downgrade_never_changes_public_parents(tmp_path):
    engine = sqlite_engine(tmp_path)
    with engine.begin() as connection:
        CanonicalBase.metadata.create_all(connection)
        before = {t: [(c["name"], str(c["type"]), c["nullable"]) for c in inspect(connection).get_columns(t)]
                  for t in inspect(connection).get_table_names()}
        cfg = config(connection)
        command.upgrade(cfg, "head")
        assert connection.scalar(text("SELECT version_num FROM py07_canonical_alembic_version")) == "20261124_01_py07_authz"
        command.check(cfg)
        command.downgrade(cfg, "base")
        assert set(inspect(connection).get_table_names()) == {*before, "py07_canonical_alembic_version"}
        for table, columns in before.items():
            assert [(c["name"], str(c["type"]), c["nullable"]) for c in inspect(connection).get_columns(table)] == columns
        command.upgrade(cfg, "head")
        command.check(cfg)
    engine.dispose()


def test_canonical_baseline_refuses_missing_parents(tmp_path):
    engine = sqlite_engine(tmp_path)
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="parents are required"):
            command.upgrade(config(connection), "head")
        connection.rollback()
        assert not any(t in inspect(connection).get_table_names() for t in ("disputes", "dispute_case", "py07_assessments"))
    engine.dispose()


def test_canonical_baseline_refuses_applied_legacy_history(tmp_path):
    engine = sqlite_engine(tmp_path)
    with engine.begin() as connection:
        CanonicalBase.metadata.create_all(connection)
        connection.exec_driver_sql("CREATE TABLE py07_alembic_version (version_num VARCHAR(32))")
        connection.exec_driver_sql("INSERT INTO py07_alembic_version VALUES ('20261118_01_py07')")
        with pytest.raises(RuntimeError, match="Legacy PY07 migration history"):
            command.upgrade(config(connection), "head")
        assert "py07_assessments" not in inspect(connection).get_table_names()
        assert connection.scalar(text("SELECT version_num FROM py07_alembic_version")) == "20261118_01_py07"
    engine.dispose()


def test_canonical_postgres_offline_ddl_has_only_owned_objects_and_canonical_fks():
    output = StringIO()
    cfg = config(output=output)
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://")
    command.upgrade(cfg, "head", sql=True)
    ddl = output.getvalue()
    assert "REFERENCES public.dispute_case (dispute_id)" in ddl
    assert "REFERENCES public.dispute_claim" in ddl and "REFERENCES public.dispute_line_item" in ddl
    assert "CREATE TABLE public." not in ddl and "pre_idr_payer.disputes" not in ddl
    assert ddl.count("CREATE TRIGGER") == 5
    output.seek(0); output.truncate(0)
    command.downgrade(cfg, "20261120_01_py07_canonical:base", sql=True)
    assert "DROP TABLE public." not in output.getvalue()


@pytest.fixture(scope="module")
def isolated_postgres(tmp_path_factory):
    """Never use DATABASE_URL: new temporary cluster, random port, synthetic role."""
    binary = Path(os.environ.get("PY07_TEST_PG_BIN", r"C:\Program Files\PostgreSQL\18\bin"))
    if not (binary / "initdb.exe").is_file():
        pytest.skip("PostgreSQL test binaries unavailable; no configured database is used.")
    directory = tmp_path_factory.mktemp("py07_pg_cluster")
    data = directory / "data"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    initialized = subprocess.run([str(binary / "initdb.exe"), "-D", str(data), "-U", "py07_test", "--auth=trust",
                                  "--no-locale", "-E", "UTF8"], capture_output=True, text=True, timeout=60, creationflags=flags)
    if initialized.returncode:
        pytest.fail("Isolated initdb failed: " + initialized.stderr[-1200:])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    def control(arguments):
        # PostgreSQL descendants can retain Windows pipe handles after pg_ctl
        # exits. A regular output file avoids communicate() waiting indefinitely.
        output = directory / "control.log"
        with output.open("w") as stream:
            result = subprocess.run([str(binary / "pg_ctl.exe"), "-D", str(data), *arguments],
                stdout=stream, stderr=subprocess.STDOUT, text=True, timeout=45, creationflags=flags)
        return result.returncode, output.read_text(errors="replace")
    started_code, started_output = control(["-l", str(directory / "server.log"),
                                          "-o", f"-h 127.0.0.1 -p {port} -F", "-w", "-t", "30", "start"])
    if started_code:
        control(["-m", "fast", "-w", "stop"])
        if "could not create restricted token" in started_output:
            pytest.skip("Windows restricted-token policy prevents temporary PostgreSQL startup; no development DB used.")
        pytest.fail("Isolated PostgreSQL startup failed; development database was not used: "
                    + started_output[-1500:])
    engine = create_engine(f"postgresql+psycopg://py07_test@127.0.0.1:{port}/postgres")
    try:
        yield engine
    finally:
        engine.dispose()
        stopped_code, _ = control(["-m", "fast", "-w", "stop"])
        assert stopped_code == 0, "Temporary PostgreSQL cluster did not shut down cleanly."


def test_live_isolated_postgres_migrations_runtime_and_immutability(isolated_postgres):
    engine = isolated_postgres
    with engine.begin() as connection:
        assert connection.exec_driver_sql("SELECT current_database()").scalar() == "postgres"
        assert int(connection.exec_driver_sql("SHOW server_version_num").scalar()) >= 180000
        CanonicalBase.metadata.create_all(connection)  # Synthetic source fixtures only.
        before = {t.name: [(c["name"], str(c["type"])) for c in inspect(connection).get_columns(t.name, schema="public")]
                  for t in CanonicalBase.metadata.tables.values()}
        command.upgrade(config(connection), "head")
        command.check(config(connection))
        connection.execute(text("SELECT set_config('py07_admin.target_database',current_database(),true)"))
        connection.exec_driver_sql(Path("backend/scripts/py07_admin/grant_lock.sql").read_text())
    dispute, org, claim, line = uuid4(), uuid4(), uuid4(), uuid4()
    with Session(engine) as session:
        session.add(CanonicalOrganization(organization_id=org, organization_name="Synthetic", organization_type="PAYER", is_active=True))
        session.flush()
        session.add(CanonicalDispute(dispute_id=dispute, organization_id=org, organization_type="PAYER", workflow_side="PAYER"))
        session.flush()
        session.add(CanonicalClaim(dispute_claim_id=claim, dispute_id=dispute, claim_number="000001"))
        session.flush()
        session.add(CanonicalLine(line_item_id=line, dispute_claim_id=claim, dispute_id=dispute, line_number=1, service_date=date(2026, 1, 1)))
        for permission in ("assessment.execute", "assessment.read", "review.create", "review.read"):
            session.add(PY07AccessGrant(subject_reference="synthetic-actor", dispute_id=dispute, permission=permission,
                role="ASSESSOR", policy_reference="synthetic-policy", active=True, valid_until=datetime.now(timezone.utc) + timedelta(days=1)))
        session.commit()
        clock = lambda: datetime.now(timezone.utc)
        result = execute_assessment(session, "synthetic-actor", dispute, ExecuteAssessmentBody(line_item_id=line), "pg-test", clock)
        assert result.dispute_claim_id == claim and result.line_item_id == line and result.eligibility.assessment_status == "UNKNOWN"
        assert execute_assessment(session, "synthetic-actor", dispute, ExecuteAssessmentBody(line_item_id=line), "pg-test", clock) == result
        review = create_review(session, "synthetic-actor", result.assessment_id, "pg-review", clock)
        assert review.package.state == "PENDING"
    with pytest.raises(DBAPIError, match="PY07 immutable record"):
        with engine.begin() as connection:
            connection.execute(PY07Assessment.__table__.delete())
    with engine.begin() as connection:
        command.downgrade(config(connection), "base")
        for name, columns in before.items():
            assert [(c["name"], str(c["type"])) for c in inspect(connection).get_columns(name, schema="public")] == columns
        assert connection.scalar(select(func.count()).select_from(CanonicalDispute)) == 1
        command.upgrade(config(connection), "head")
        command.check(config(connection))
