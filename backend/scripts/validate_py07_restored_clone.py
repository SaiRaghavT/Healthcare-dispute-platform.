"""Stage 8D-1: guarded backup/restore and validation, never source migrations.

Archives/manifests belong in an ACL-protected local application-data directory,
outside Git. Output contains status/counts only, never records or credentials.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4
import xml.etree.ElementTree as ET

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text, ForeignKeyConstraint, MetaData, Table
from sqlalchemy.engine import make_url

from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.py07_persistence_models import PY07Base

SOURCE = "healthcare_dispute_db_1"
REVISION = "20261120_01_py07_canonical"
CLONE_RE = re.compile(r"py07_8d1_clone_\d{14}_[a-f0-9]{8}\Z")
BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def check(condition, label):
    if not condition:
        raise RuntimeError(label)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def base_url():
    url = make_url(settings.database_url)
    check(url.get_backend_name() == "postgresql" and url.host in {"localhost", "127.0.0.1", "::1"}, "local_postgres_required")
    return url


def engine(database):
    check(database in {SOURCE, "postgres"} or CLONE_RE.fullmatch(database), "invalid_database")
    return create_engine(base_url().set(database=database), connect_args={"connect_timeout": 10}, pool_pre_ping=True)


def guard(connection, database, *, clone=False):
    check(not clone or database != SOURCE and CLONE_RE.fullmatch(database), "source_write_forbidden")
    check(connection.exec_driver_sql("SELECT current_database()").scalar() == database, "actual_database_mismatch")
    if clone:
        owner = connection.exec_driver_sql(
            "SELECT datdba=(SELECT oid FROM pg_roles WHERE rolname=current_user) "
            "FROM pg_database WHERE datname=current_database()").scalar()
        check(owner, "clone_ownership_mismatch")


def pgtool(name, args, *, readonly=False):
    url = base_url()
    environment = dict(os.environ)
    for key in ("PGSERVICE", "PGSERVICEFILE", "PGDATABASE", "PGOPTIONS"):
        environment.pop(key, None)
    if url.password is not None:
        environment["PGPASSWORD"] = url.password  # Child environment only; never argv/output/files.
    if readonly:
        environment["PGOPTIONS"] = "-c default_transaction_read_only=on"
    result = subprocess.run([str(BIN / (name + ".exe")), *args], env=environment,
        capture_output=True, timeout=1800, creationflags=FLAGS)
    check(result.returncode == 0, name + "_failed")
    return result.stdout


def connection_args(database):
    url = base_url()
    return ["--host", url.host, "--port", str(url.port or 5432), "--username", url.username, "--no-password", "--dbname", database]


def setup_read(connection):
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
    connection.exec_driver_sql("SET LOCAL timezone = 'UTC'")
    connection.exec_driver_sql("SET LOCAL datestyle = 'ISO, YMD'")
    connection.exec_driver_sql("SET LOCAL search_path = public, pg_catalog")


def fixture_predicate(connection, key, params, prefix):
    quote = connection.dialect.identifier_preparer.quote
    parts = []
    for index, (column, value) in enumerate(sorted(key.items())):
        parameter = f"{prefix}_{index}"
        params[parameter] = str(value)
        parts.append(f"t.{quote(column)}::text=:{parameter}")
    return " AND ".join(parts)


def verify_fixture_rows(connection, rows):
    quote = connection.dialect.identifier_preparer.quote
    inspector = inspect(connection)
    for name, entries in rows.items():
        pk = set(inspector.get_pk_constraint(name, schema="public")["constrained_columns"])
        for entry in entries:
            check(set(entry["key"]) == pk, "fixture_primary_key_mismatch")
            parameters = {}
            where = fixture_predicate(connection, entry["key"], parameters, "fixture")
            hashes = connection.execute(text(f"SELECT encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') FROM public.{quote(name)} AS t WHERE {where}"), parameters).scalars().all()
            check(hashes == [entry["sha256"]], "synthetic_fixture_changed")


def fingerprint(connection, relations=None, *, include_data=True, excluded_rows=None):
    if relations is None:
        relations = [dict(r) for r in connection.execute(text("SELECT c.relname AS name,c.relkind AS kind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S') ORDER BY c.relname")).mappings()]
    names = [r["name"] for r in relations]
    rows = {}
    quote = connection.dialect.identifier_preparer.quote
    for relation in relations:
        if not include_data:
            continue
        table = "public." + quote(relation["name"])
        if relation["kind"] in {"r", "p", "m"}:
            hasher, count = hashlib.sha256(), 0
            parameters = {}
            exclusions = ["(" + fixture_predicate(connection, entry["key"], parameters, f"exclude_{index}") + ")"
                          for index, entry in enumerate((excluded_rows or {}).get(relation["name"], []))]
            where = " WHERE NOT (" + " OR ".join(exclusions) + ")" if exclusions else ""
            query = f"SELECT encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') AS h FROM {table} AS t{where} ORDER BY h"
            for value in connection.execution_options(stream_results=True).execute(text(query), parameters).scalars():
                hasher.update(value.encode("ascii")); count += 1
            connection.execution_options(stream_results=False)
            rows[relation["name"]] = {"count": count, "sha256": hasher.hexdigest()}
        elif relation["kind"] == "S":
            rows[relation["name"]] = digest(list(connection.exec_driver_sql("SELECT last_value,is_called FROM " + table).one()))
    structure = {}
    queries = {
        "columns": "SELECT c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,pg_get_expr(d.adbin,d.adrelid) AS default_expr FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum WHERE n.nspname='public' AND c.relname=ANY(:names) AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum",
        "constraints": "SELECT c.relname,x.conname,x.contype,x.convalidated,pg_get_constraintdef(x.oid) FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY(:names) ORDER BY c.relname,x.conname",
        "indexes": "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' AND tablename=ANY(:names) ORDER BY tablename,indexname",
        "triggers": "SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY(:names) AND NOT t.tgisinternal ORDER BY c.relname,t.tgname",
        "views": "SELECT c.relname,pg_get_viewdef(c.oid) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY(:names) AND c.relkind IN ('v','m') ORDER BY c.relname",
    }
    for name, sql in queries.items():
        structure[name] = [list(r) for r in connection.execute(text(sql), {"names": names})]
    return {"relations": relations, "data": rows, "schema_sha256": digest(structure)}


def cfg(connection):
    result = Config("backend/alembic_py07_canonical.ini")
    result.attributes["connection"] = connection
    return result


def verify_migration(connection):
    inspector = inspect(connection)
    tables = {t.name for t in PY07Base.metadata.tables.values()}
    check(set(inspector.get_table_names(schema="pre_idr_payer")) == tables, "owned_tables_mismatch")
    check(connection.exec_driver_sql("SELECT version_num FROM public.py07_canonical_alembic_version").scalar() == REVISION, "ledger_mismatch")
    fk_count = index_count = 0
    for table in PY07Base.metadata.tables.values():
        expected = {(tuple(c.parent.name for c in x.elements), x.elements[0].column.table.schema,
                     x.elements[0].column.table.name, tuple(c.column.name for c in x.elements))
                    for x in table.constraints if isinstance(x, ForeignKeyConstraint)}
        actual = {(tuple(x["constrained_columns"]), x["referred_schema"] or "public", x["referred_table"], tuple(x["referred_columns"]))
                  for x in inspector.get_foreign_keys(table.name, schema="pre_idr_payer")}
        check(actual == expected, "foreign_key_mismatch")
        fk_count += len(actual)
        expected_pk = [c.name for c in table.primary_key.columns]
        check(inspector.get_pk_constraint(table.name, schema="pre_idr_payer")["constrained_columns"] == expected_pk, "primary_key_mismatch")
        for index in table.indexes:
            check(index.name in {i["name"] for i in inspector.get_indexes(table.name, schema="pre_idr_payer")}, "missing_index")
    trigger_count = connection.exec_driver_sql("SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='pre_idr_payer' AND NOT t.tgisinternal AND t.tgenabled='O'").scalar()
    check(trigger_count == 4, "immutable_trigger_mismatch")
    check(not connection.exec_driver_sql("SELECT EXISTS(SELECT 1 FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='pre_idr_payer' AND NOT c.convalidated)").scalar(), "unvalidated_constraint")
    command.check(cfg(connection))
    index_count = len(inspector.get_indexes("py07_assessments", schema="pre_idr_payer"))
    total_indexes = connection.exec_driver_sql("SELECT count(*) FROM pg_indexes WHERE schemaname='pre_idr_payer'").scalar()
    return {"tables": len(tables), "foreign_keys": fk_count, "indexes": total_indexes, "triggers": trigger_count}


def save(path, manifest):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    temporary.replace(path)


def public_writes(connection, names):
    connection.exec_driver_sql("SELECT pg_stat_clear_snapshot()")
    return [list(r) for r in connection.execute(text(
        "SELECT relname,n_tup_ins,n_tup_upd,n_tup_del FROM pg_stat_user_tables "
        "WHERE schemaname='public' AND relname=ANY(:names) ORDER BY relname"), {"names": names})]


def seed_fixtures(path, manifest, target):
    check(manifest["phase"] == "upgraded" and "fixture_plan" not in manifest, "fresh_fixture_plan_required")
    tag = "SYNTH-PY07-8D1-" + uuid4().hex
    identifiers = {name: uuid4() for name in ("payer", "provider", "case", "claim", "line")}
    manifest["fixture_plan"] = {"tag": tag, "ids": {k: str(v) for k, v in identifiers.items()}, "status": "pending"}
    save(path, manifest)
    owned = {}
    from datetime import date
    with target.begin() as connection:
        guard(connection, manifest["clone"], clone=True)
        connection.exec_driver_sql("SET LOCAL timezone='UTC'")
        connection.exec_driver_sql("SET LOCAL datestyle='ISO, YMD'")
        connection.exec_driver_sql("SET LOCAL search_path=public,pg_catalog")
        verify_migration(connection)
        names = [r["name"] for r in manifest["baseline"]["relations"]]
        check(public_writes(connection, names) == manifest["clone_public_write_counts"], "pre_fixture_public_writes_changed")
        metadata = MetaData()
        def insert(name, values, key):
            table = Table(name, metadata, schema="public", autoload_with=connection)
            connection.execute(table.insert().values(**values))
            owned.setdefault(name, []).append({"key": {k: str(v) for k, v in key.items()}})
        for kind, label in (("payer", "PAYER"), ("provider", "PROVIDER")):
            insert("organization", {"organization_id": identifiers[kind], "organization_name": tag + " " + label,
                   "organization_type": label, "is_active": True}, {"organization_id": identifiers[kind]})
        insert("dispute_case", {"dispute_id": identifiers["case"], "organization_id": identifiers["payer"],
            "opposing_organization_id": identifiers["provider"], "organization_type": "PAYER", "opposing_organization_type": "PROVIDER",
            "dispute_reference": tag, "dispute_type": "SYNTHETIC_TEST", "workflow_side": "PAYER",
            "title": "Synthetic PY07 runtime fixture - no patient", "description": tag, "status": "DRAFT",
            "source_system": tag, "external_reference": tag, "currency": None}, {"dispute_id": identifiers["case"]})
        for kind, role in (("payer", "PRIMARY"), ("provider", "OPPOSING")):
            insert("dispute_party", {"dispute_id": identifiers["case"], "organization_id": identifiers[kind],
                   "party_role": role, "is_active": True}, {"dispute_id": identifiers["case"], "organization_id": identifiers[kind]})
        insert("dispute_claim", {"dispute_claim_id": identifiers["claim"], "dispute_id": identifiers["case"],
            "claim_number": tag, "source_system": tag, "patient_id": None, "patient_reference": None, "currency": None},
            {"dispute_claim_id": identifiers["claim"]})
        insert("dispute_line_item", {"line_item_id": identifiers["line"], "dispute_claim_id": identifiers["claim"],
            "dispute_id": identifiers["case"], "line_number": 1, "service_date": date(2026, 1, 15),
            "service_code": "SYNTH-001", "service_code_system": "urn:py07:synthetic", "source_system": tag, "currency": None},
            {"line_item_id": identifiers["line"]})
        changes = [dict(r) for r in connection.execute(text("SELECT relname,n_tup_ins,n_tup_upd,n_tup_del FROM pg_stat_xact_user_tables WHERE schemaname='public' AND (n_tup_ins<>0 OR n_tup_upd<>0 OR n_tup_del<>0)")).mappings()]
        check({r["relname"] for r in changes} == set(owned), "unexpected_fixture_table_write")
        check(all(r["n_tup_upd"] == r["n_tup_del"] == 0 and r["n_tup_ins"] == len(owned[r["relname"]]) for r in changes), "fixture_must_be_insert_only")
        quote = connection.dialect.identifier_preparer.quote
        for name, entries in owned.items():
            for entry in entries:
                params = {}; where = fixture_predicate(connection, entry["key"], params, "owned")
                entry["sha256"] = connection.execute(text(f"SELECT encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') FROM public.{quote(name)} AS t WHERE {where}"), params).scalar_one()
        verify_fixture_rows(connection, owned)
        connection.exec_driver_sql("SELECT pg_stat_force_next_flush()")
    target.dispose()  # Closing the seed backend flushes its write statistics.
    original_stats = manifest["clone_public_write_counts"]
    manifest["synthetic_fixtures"] = {"tag": tag, "ids": manifest["fixture_plan"]["ids"], "rows": owned,
                                      "original_public_write_counts": original_stats, "status": "ready"}
    manifest["clone_public_write_counts"] = [[name, inserts + len(owned.get(name, [])), updates, deletes]
                                             for name, inserts, updates, deletes in original_stats]
    manifest["fixture_plan"]["status"] = "ready"
    save(path, manifest)
    print(json.dumps({"status": "synthetic_fixtures_ready", "clone": manifest["clone"],
                      "inserted_rows": {name: len(rows) for name, rows in owned.items()}, "patient_rows_created": 0}))


def prepare():
    for tool in ("pg_dump", "pg_restore"):
        check(b"18." in pgtool(tool, ["--version"]), "postgres_18_tools_required")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "_" + uuid4().hex[:8]
    directory = Path(os.environ["LOCALAPPDATA"]) / "PreIDR" / "py07-validation" / stamp
    directory.mkdir(parents=True, exist_ok=False)
    identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True).stdout
    sid = next(csv.reader([identity.strip()]))[-1]
    secured = subprocess.run(["icacls", str(directory), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"], capture_output=True)
    check(secured.returncode == 0, "backup_acl_failed")
    archive = directory / (SOURCE + ".dump")
    source = engine(SOURCE)
    with source.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            setup_read(connection); guard(connection, SOURCE)
            check(int(connection.exec_driver_sql("SHOW server_version_num").scalar()) // 10000 == 18, "postgres_18_required")
            snapshot = connection.exec_driver_sql("SELECT pg_export_snapshot()").scalar()
            before = fingerprint(connection)
            check(len([r for r in before["relations"] if r["kind"] in {"r", "p"}]) == 41, "unexpected_source_table_inventory")
            pgtool("pg_dump", [*connection_args(SOURCE), "--format=custom", "--snapshot", snapshot, "--file", str(archive)], readonly=True)
    source.dispose()
    check(archive.is_file() and archive.stat().st_size > 0, "empty_backup")
    toc = pgtool("pg_restore", ["--list", str(archive)])
    pgtool("pg_restore", ["--file", os.devnull, str(archive)])  # Decompress/read the entire archive, no SQL execution.
    backup_hash = hashlib.file_digest(archive.open("rb"), "sha256").hexdigest()
    clone = "py07_8d1_clone_" + stamp
    manifest = {"stage": "PY07_8D1", "source": SOURCE, "clone": clone, "archive": str(archive),
                "archive_sha256": backup_hash, "toc_sha256": hashlib.sha256(toc).hexdigest(), "baseline": before, "phase": "backup_verified"}
    path = directory / "manifest.json"; save(path, manifest)
    admin = engine("postgres")
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        guard(connection, "postgres")
        check(CLONE_RE.fullmatch(clone) and clone != SOURCE, "clone_name_required")
        check(not connection.execute(text("SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname=:name)"), {"name": clone}).scalar(), "clone_already_exists")
        quoted = connection.dialect.identifier_preparer.quote(clone)
        connection.exec_driver_sql("CREATE DATABASE " + quoted + " TEMPLATE template0")
        connection.exec_driver_sql("REVOKE CONNECT,TEMPORARY ON DATABASE " + quoted + " FROM PUBLIC")
    admin.dispose()
    target = engine(clone)
    with target.connect() as connection:
        guard(connection, clone, clone=True)
    pgtool("pg_restore", [*connection_args(clone), "--exit-on-error", "--single-transaction", "--no-owner", "--no-privileges", str(archive)])
    with target.begin() as connection:
        setup_read(connection); guard(connection, clone, clone=True)
        check(fingerprint(connection) == before, "restore_fingerprint_mismatch")
    target.dispose()
    manifest["phase"] = "restored"; save(path, manifest)
    print(json.dumps({"status": "backup_and_restore_verified", "manifest": str(path), "clone": clone,
                      "backup_bytes": archive.stat().st_size, "tables": 41, "rows": sum(v["count"] for v in before["data"].values() if isinstance(v, dict))}))


def operate(action, path, report=None):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    check(manifest["stage"] == "PY07_8D1" and manifest["source"] == SOURCE and CLONE_RE.fullmatch(manifest["clone"]), "invalid_manifest")
    clone = manifest["clone"]
    with Path(manifest["archive"]).open("rb") as stream:
        check(hashlib.file_digest(stream, "sha256").hexdigest() == manifest["archive_sha256"], "backup_changed")
    target = engine(clone)
    if action == "seed-fixtures":
        seed_fixtures(path, manifest, target)
        return
    def preserved(*, full=False):
        with target.begin() as connection:
            setup_read(connection); guard(connection, clone, clone=True)
            synthetic_rows = manifest.get("synthetic_fixtures", {}).get("rows", {})
            verify_fixture_rows(connection, synthetic_rows)
            current = fingerprint(connection, manifest["baseline"]["relations"], include_data=full, excluded_rows=synthetic_rows)
            check(current["schema_sha256"] == manifest["baseline"]["schema_sha256"], "existing_clone_schema_changed")
            if full:
                check(current == manifest["baseline"], "existing_clone_data_changed")
            if "clone_public_write_counts" in manifest:
                names = [r["name"] for r in manifest["baseline"]["relations"]]
                check(public_writes(connection, names) == manifest["clone_public_write_counts"], "existing_clone_public_writes_detected")
    if action == "verify-resume":
        check(manifest["phase"] == "restored", "verified_restore_required")
        with target.begin() as connection:
            setup_read(connection); guard(connection, clone, clone=True)
            stats = public_writes(connection, [r["name"] for r in manifest["baseline"]["relations"]])
            inserted = {r[0]: r[1] for r in stats}
            check(all(inserted.get(name) == item["count"] for name, item in manifest["baseline"]["data"].items()
                      if isinstance(item, dict)), "restored_row_counts_changed")
            check(not any(r[2] or r[3] for r in stats), "clone_public_rows_changed_since_restore")
        preserved()
        source = engine(SOURCE)
        with source.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                setup_read(connection); guard(connection, SOURCE)
                check(fingerprint(connection) == manifest["baseline"], "source_changed_since_exported_backup_snapshot")
        source.dispose()
        manifest["resume_verified_at"] = datetime.now(timezone.utc).isoformat()
        manifest["source_snapshot_consistency"] = "exported_repeatable_read_backup_and_current_repeatable_read_match"
    elif action == "upgrade":
        check(manifest["phase"] == "restored", "restore_verification_required")
        check(bool(manifest.get("resume_verified_at")), "resume_source_verification_required")
        # prepare already compared every restored row with its exported source
        # snapshot. Track original-table writes rather than repeat that scan with
        # no intervening operation; retain full checks after runtime and DDL cycle.
        with target.begin() as connection:
            setup_read(connection); guard(connection, clone, clone=True)
            manifest["clone_public_write_counts"] = public_writes(connection, [r["name"] for r in manifest["baseline"]["relations"]])
        preserved()
        with target.begin() as connection:
            guard(connection, clone, clone=True)
            command.upgrade(cfg(connection), REVISION)
            manifest["migration"] = verify_migration(connection)
        preserved(); manifest["phase"] = "upgraded"
    elif action == "cycle":
        check(manifest["phase"] == "upgraded" and report is not None, "runtime_report_required")
        tree = ET.parse(report).getroot()
        suites = [tree] if tree.tag == "testsuite" else list(tree.findall("testsuite"))
        results = {key: sum(int(s.get(key, "0")) for s in suites) for key in ("tests", "errors", "failures", "skipped")}
        check(results["tests"] == 12 and not any(results[k] for k in ("errors", "failures", "skipped")), "runtime_checks_did_not_pass")
        preserved(full=True)
        with target.begin() as connection:
            guard(connection, clone, clone=True); command.downgrade(cfg(connection), "base")
            check(not inspect(connection).get_table_names(schema="pre_idr_payer"), "downgrade_objects_remain")
        preserved()
        with target.begin() as connection:
            guard(connection, clone, clone=True); command.upgrade(cfg(connection), REVISION)
            manifest["migration"] = verify_migration(connection)
        preserved(full=True); manifest["runtime"] = results; manifest["phase"] = "cycled"
    elif action in {"source-check", "cleanup"}:
        check(manifest["phase"] in {"cycled", "source_verified"}, "cycle_required")
        source = engine(SOURCE)
        with source.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                setup_read(connection); guard(connection, SOURCE)
                check(fingerprint(connection) == manifest["baseline"], "source_changed_during_validation")
                check(connection.exec_driver_sql("SELECT to_regnamespace('pre_idr_payer')").scalar() is None, "source_migration_detected")
        source.dispose(); manifest["phase"] = "source_verified"
        if action == "cleanup":
            with target.connect() as connection:
                guard(connection, clone, clone=True)
            target.dispose()
            admin = engine("postgres")
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                guard(connection, "postgres")
                check(clone != SOURCE and CLONE_RE.fullmatch(clone), "source_drop_forbidden")
                quoted = connection.dialect.identifier_preparer.quote(clone)
                connection.exec_driver_sql("DROP DATABASE " + quoted)  # Never FORCE or terminate unrelated sessions.
            admin.dispose(); manifest["phase"] = "clone_removed"
    target.dispose(); save(path, manifest)
    print(json.dumps({"status": manifest["phase"], "clone": clone, "migration": manifest.get("migration"), "runtime": manifest.get("runtime")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "verify-resume", "upgrade", "seed-fixtures", "cycle", "source-check", "cleanup"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        prepare() if args.action == "prepare" else operate(args.action, args.manifest, args.report)
    except Exception as exc:
        # Exception strings/tracebacks can include database records or credentials.
        label = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        print(json.dumps({"status": "STOP", "action": args.action, "reason": label,
                          "sqlstate": getattr(getattr(exc, "orig", None), "sqlstate", None)}))
        sys.exit(1)
