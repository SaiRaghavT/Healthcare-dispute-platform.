"""Opt-in A01 PostgreSQL acceptance. No DDL, migrations or cleanup."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text, event
from sqlalchemy.exc import DBAPIError

from tests.support.postgres_isolation import create_verified_test_engine, load_disposable_postgres_target, verify_disposable_connection
from tests.support.a02_existing_schema import RollbackScope, schema_manifest, schema_digest
from tests.unit.provider_preidr.test_a01_release_fixes import deployment_document
from tests.unit.provider_preidr.test_a01_fhir_r4 import fixture

pytestmark = pytest.mark.skipif(os.environ.get("PROVIDER_PREIDR_A01_PG_ACCEPTANCE") != "1", reason="Explicit disposable A01 PostgreSQL authorization required")
_fatal = False
SCHEMA_REVISION = "20261118_0017"


def verify_acceptance_schema(connection):
    expected = os.environ.get("PROVIDER_PREIDR_A01_ACCEPTANCE_SCHEMA_SHA256", "")
    assert re.fullmatch(r"[0-9a-f]{64}", expected), "An independently reviewed 0017 catalog digest is required"
    assert connection.scalar(text("SELECT version_num FROM public.alembic_version")) == SCHEMA_REVISION
    assert schema_digest(schema_manifest(connection)) == expected
    assert connection.scalar(text("SELECT to_regclass('public.claim_approval_decision')")) is None
    assert not connection.scalar(text("SELECT EXISTS(SELECT 1 FROM public.app_permission WHERE code='claim:approve')"))


def fingerprint(c, key):
    tables = list(c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).scalars())
    digest = hmac.new(key, digestmod=hashlib.sha256)
    digest.update(schema_digest(schema_manifest(c)).encode())
    for table in tables:
        digest.update(table.encode())
        quoted = c.dialect.identifier_preparer.quote(table)
        for row in c.execute(text(f"SELECT row_to_json(t)::text FROM public.{quoted} t ORDER BY row_to_json(t)::text")):
            digest.update(row[0].encode()); digest.update(b"\x00")
    return digest.digest()


@pytest.fixture
def a01_scope(monkeypatch, record_property):
    global _fatal
    assert not _fatal, "A prior containment failure blocks further tests"
    assert not os.environ.get("PYTEST_XDIST_WORKER")
    target = load_disposable_postgres_target("a02_api")
    assert target.schema_mode == "existing-rollback"
    engine = create_verified_test_engine("a02_api")
    key = secrets.token_bytes(32)
    try:
        with engine.connect().execution_options(isolation_level="READ COMMITTED") as c:
            with c.begin():
                c.execute(text("SET TRANSACTION READ ONLY"))
                verify_disposable_connection(c, target)
                verify_acceptance_schema(c)
                before = fingerprint(c, key)
            outer = c.begin()
            scope = RollbackScope(c, outer)
            tables = list(c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).scalars())
            c.execute(text("LOCK TABLE " + ",".join("public."+c.dialect.identifier_preparer.quote(t) for t in tables) + " IN SHARE ROW EXCLUSIVE MODE NOWAIT"))
            assert before == fingerprint(c, key)
            counters = {"immediate": 0, "deferred": 0, "outer_commits": 0}
            scope.evidence_counters = counters
            def sql_probe(connection, cursor, statement, parameters, context, executemany):
                normalized = " ".join(statement.upper().split())
                if normalized == "SET CONSTRAINTS ALL IMMEDIATE": counters["immediate"] += 1
                if normalized.startswith("SET CONSTRAINTS ") and normalized.endswith(" DEFERRED"): counters["deferred"] += 1
            def commit_probe(connection): counters["outer_commits"] += 1
            event.listen(c, "before_cursor_execute", sql_probe)
            event.listen(c, "commit", commit_probe)
            try:
                with scope.guards(monkeypatch):
                    yield scope
            finally:
                scope.rollback()
                event.remove(c, "before_cursor_execute", sql_probe)
                event.remove(c, "commit", commit_probe)
                assert counters["outer_commits"] == 0
                assert counters["immediate"] == counters["deferred"]
                with c.begin():
                    c.execute(text("SET TRANSACTION READ ONLY"))
                    verify_disposable_connection(c, target)
                    assert before == fingerprint(c, key)
                for label in ("outer_rollback", "connection_containment"):
                    record_property(label, "PASS")
                record_property("fingerprint_equal", "true")
                record_property("commit_constraint_checks", counters["immediate"])
                record_property("outer_commits", counters["outer_commits"])
    except BaseException:
        _fatal = True
        raise
    finally:
        engine.dispose()


@pytest.fixture
def workflow(a01_scope, monkeypatch, tmp_path):
    from backend.app.main import app
    from backend.app.core.database import get_db
    from backend.app.core.human_auth import create_access_token
    from backend.app.modules.provider_preidr.services.A01_claim_intake import a01_deployment as deployment
    from backend.app.modules.provider_preidr.agents.a01_claim_intake import r4_policy as policy
    from backend.app.modules.provider_preidr.api import a03_underpayment
    # Rollback tests verify audit contents/atomicity, not independent durability.
    monkeypatch.setattr(a03_underpayment, "get_session_factory", lambda: a01_scope.session)
    config, user = deployment_document()
    connector = config["connectors"][0]
    source = "SYNTHETIC_A01_PG_" + uuid4().hex[:12]
    connector["source_system"] = source
    provider = connector["provider_organization_id"]
    payload = fixture(); payload["id"] = "SYNTH-PG-" + uuid4().hex
    family = uuid4()
    mappings = (policy.CONNECTOR_POLICIES, policy.AUTHORIZED_IMPORT_SOURCES, deployment._directories)
    old = [dict(v) for v in mappings]
    overrides = dict(app.dependency_overrides)
    loaded_path = deployment._loaded_path
    with a01_scope.session() as db:
        for row in connector["references"]:
            kind = row["reference"].split("/")[0]
            if kind == "Organization":
                db.execute(text("INSERT INTO public.organization(organization_id,organization_name,organization_type,is_active) VALUES (:id,'SYNTHETIC ACCEPTANCE',:kind,true)"), {"id": row["internal_id"], "kind": row["organization_type"]})
            elif kind == "Patient":
                db.execute(text("INSERT INTO public.patient(patient_id,external_patient_id,is_active) VALUES (:id,:external,true)"), {"id": row["internal_id"], "external": "SYNTHETIC-PG-"+uuid4().hex})
        email = f"synthetic-{user}@example.invalid"
        db.execute(text("INSERT INTO public.app_user(user_id,email,full_name,email_normalized,display_name,is_active) VALUES (:id,:email,'SYNTHETIC',:email,'SYNTHETIC',true)"), {"id": user, "email": email})
        role = db.execute(text("SELECT role_id FROM public.app_role WHERE code='PROVIDER'")).scalar_one()
        db.execute(text("INSERT INTO public.app_user_role(user_id,role_id) VALUES (:id,:role)"), {"id": user, "role": role})
        membership = db.execute(text("SELECT role_id FROM public.role WHERE role_name='PROVIDER_ADMIN'")).scalar_one_or_none()
        if membership is None:
            membership = db.execute(text("INSERT INTO public.role(role_name,organization_type) VALUES ('PROVIDER_ADMIN','PROVIDER') RETURNING role_id")).scalar_one()
        db.execute(text("INSERT INTO public.user_organization(user_id,organization_id,role_id,organization_type) VALUES (:id,:provider,:role,'PROVIDER')"), {"id": user, "provider": provider, "role": membership})
        db.execute(text("INSERT INTO public.app_user_session(session_id,token_family_id,user_id,refresh_token_hash,csrf_token_hash,expires_at) VALUES (:sid,:fid,:id,:refresh,:csrf,:expires)"), {"sid": uuid4(), "fid": family, "id": user, "refresh": secrets.token_hex(32), "csrf": secrets.token_hex(32), "expires": datetime.now(timezone.utc)+timedelta(hours=1)})
        db.commit()
    path = tmp_path / "synthetic-a01.json"; path.write_text(json.dumps(config))
    monkeypatch.setenv("PROVIDER_PREIDR_A01_CONFIG", str(path))
    token, _ = create_access_token(user, family)
    def test_db():
        with a01_scope.session() as db:
            yield db
    app.dependency_overrides[get_db] = test_db
    try:
        with TestClient(app) as client:
            a01_scope.guard_client(client, monkeypatch)
            client.headers.update({"Authorization": f"Bearer {token}"})
            yield SimpleNamespace(scope=a01_scope, client=client, provider=provider, user=user, source=source,
                payload=payload, base=f"/api/v1/provider-preidr/organizations/{provider}", config=config)
    finally:
        app.dependency_overrides.clear(); app.dependency_overrides.update(overrides)
        for mapping, saved in zip(mappings, old):
            mapping.clear(); mapping.update(saved)
        deployment._loaded_path = loaded_path


def import_and_register(w):
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json
    body = lossless_json({"source_system": w.source, "claim": w.payload}).encode()
    response = w.client.post(w.base+"/claim-imports", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 201
    receipt = response.json()
    assert receipt["intake_status"] == "APPROVED"
    history = w.client.get(w.base + f"/claim-intakes/{receipt['intake_id']}/history")
    assert history.status_code == 200, history.text
    canonical = history.json()["registration"]
    assert canonical["canonical_claim_id"] == receipt["canonical_claim_id"]
    return receipt, canonical, body


def test_provider_submission_canonicalizes_and_replays_safely(workflow):
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json
    w = workflow
    body = lossless_json({"source_system": w.source, "claim": w.payload}).encode()
    path = w.base + "/claim-submissions"
    kwargs = {"params": {"source_system": w.source}, "content": body,
              "headers": {"Content-Type": "application/json"}}
    response = w.client.post(path, **kwargs)
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["intake_status"] == "APPROVED"
    assert receipt["canonical_claim_id"]
    replay = w.client.post(path, **kwargs)
    assert replay.status_code == 201 and replay.json() == receipt
    detail = w.client.get("/api/v1/provider-preidr/claim-intake-monitor/" + receipt["intake_id"]).json()
    assert detail["registrations"][0]["canonical_claim_id"] == receipt["canonical_claim_id"]
    assert any(event["automatic_registration"] for event in detail["review_events"])
    assert not detail["a02_ready"]
    assert detail["intake"]["linked_dispute_id"] is None


def submit_import(w, payload=None):
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json
    return w.client.post(w.base+"/claim-imports", content=lossless_json({"source_system": w.source, "claim": payload if payload is not None else w.payload}).encode(), headers={"Content-Type": "application/json"})


def test_original_request_hash_and_no_dispute_creation(workflow):
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest
    w = workflow
    with w.scope.session() as db:
        before = [db.execute(text(f"SELECT count(*) FROM public.{t}")).scalar_one() for t in ("dispute_case", "dispute_claim", "dispute_line_item")]
    receipt, canonical, body = import_and_register(w)
    with w.scope.session() as db:
        evidence = db.execute(text("SELECT validation_result->'_a01_source' FROM public.claim_intake WHERE intake_id=:id"), {"id": receipt["intake_id"]}).scalar_one()
        assert evidence["original_request"].encode() == body
        assert evidence["original_request_sha256"] == hashlib.sha256(body).hexdigest()
        digest = db.execute(text("SELECT source_payload_sha256 FROM public.canonical_claim WHERE canonical_claim_id=:id"), {"id": canonical["canonical_claim_id"]}).scalar_one()
        assert digest == source_digest(w.payload)
        assert before == [db.execute(text(f"SELECT count(*) FROM public.{t}")).scalar_one() for t in ("dispute_case", "dispute_claim", "dispute_line_item")]


def test_real_trigger_rejects_source_and_canonical_updates(workflow):
    receipt, canonical, _ = import_and_register(workflow)
    for statement, identity, sqlstate in [
        ("UPDATE public.claim_intake SET raw_source='{}'::jsonb WHERE intake_id=:id", receipt["intake_id"], "23514"),
        ("UPDATE public.canonical_claim SET registration_comment='tampered' WHERE canonical_claim_id=:id", canonical["canonical_claim_id"], "P0001"),
    ]:
        with workflow.scope.session() as db:
            with pytest.raises(DBAPIError) as failure:
                db.execute(text(statement), {"id": identity})
            assert failure.value.orig.pgcode == sqlstate
            db.rollback()
    with workflow.scope.session() as db:
        triggers = dict(db.execute(text("SELECT tgname,tgenabled FROM pg_trigger WHERE tgrelid='public.claim_intake'::regclass AND tgname IN ('trg_protect_a01_source_evidence','trg_no_truncate_a01_source_evidence')")).all())
        assert triggers == {"trg_protect_a01_source_evidence": "O", "trg_no_truncate_a01_source_evidence": "O"}


def test_replay_revision_and_cross_tenant_access(workflow):
    w = workflow; receipt, canonical, body = import_and_register(w)
    replay = w.client.post(w.base+"/claim-imports", content=body, headers={"Content-Type": "application/json"})
    assert replay.status_code == 201 and replay.json()["intake_id"] == receipt["intake_id"]
    changed = dict(w.payload); changed["meta"] = {**changed["meta"], "versionId": "opaque-revision-B"}
    revision = submit_import(w, changed)
    assert revision.status_code == 201 and revision.json()["intake_status"] == "DUPLICATE_REVIEW"
    decision = w.client.post(w.base+f"/claim-intakes/{revision.json()['intake_id']}/duplicate-review", json={"decision": "RETURN_FOR_CORRECTION", "reason": "Synthetic revision review"})
    assert decision.status_code == 200 and decision.json()["intake_status"] == "RETURNED_FOR_CORRECTION"
    monitor = "/api/v1/provider-preidr/claim-intake-monitor"
    original_id = receipt["intake_id"]
    revision_id = revision.json()["intake_id"]
    raw = w.client.get(monitor).json()
    assert {original_id, revision_id} <= {row["intake_id"] for row in raw["items"]}
    explorer = w.client.get(monitor, params={"explorer": True}).json()
    visible = {row["intake_id"] for row in explorer["items"]}
    assert original_id in visible and revision_id not in visible
    history = w.client.get(monitor + "/" + original_id).json()["related_receipts"]
    assert revision_id in {row["intake_id"] for row in history}
    assert w.client.get(f"/api/v1/provider-preidr/organizations/{uuid4()}/canonical-claims").status_code == 404


def test_numeric_precision_rejected_before_registration(workflow):
    from decimal import Decimal
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json
    w = workflow; w.payload["item"][0]["net"]["value"] = Decimal("1.001")
    response = w.client.post(w.base+"/claim-imports", content=lossless_json({"source_system": w.source, "claim": w.payload}).encode(), headers={"Content-Type": "application/json"})
    assert response.status_code == 201 and response.json()["intake_status"] == "VALIDATION_FAILED"
    with w.scope.session() as db:
        assert db.execute(text("SELECT source_net_amount FROM public.claim_intake_line WHERE intake_id=:id"), {"id": response.json()["intake_id"]}).scalar_one() is None
    assert w.client.post(w.base+f"/claim-intakes/{response.json()['intake_id']}/registration", json={}).status_code == 404


def test_registration_audit_failure_is_atomic(workflow, monkeypatch):
    from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as service
    from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import BusinessAuditEventType
    w = workflow
    original_audit = service.record_business_audit_event
    def fail(*args, **kwargs):
        if kwargs["event_type"] == BusinessAuditEventType.A01_CLAIM_REGISTERED:
            raise RuntimeError("synthetic audit failure")
        return original_audit(*args, **kwargs)
    monkeypatch.setattr(service, "record_business_audit_event", fail)
    with pytest.raises(RuntimeError, match="synthetic audit failure"):
        submit_import(w)
    with w.scope.session() as db:
        scope = {"provider": w.provider, "source": w.source}
        for table in ("canonical_claim", "claim_intake"):
            assert db.scalar(text(f"SELECT count(*) FROM public.{table} WHERE provider_organization_id=:provider AND source_system=:source"), scope) == 0


def test_related_reference_scope_failure_cannot_register(workflow, monkeypatch, tmp_path):
    from copy import deepcopy
    w = workflow
    config = deepcopy(w.config)
    coverage = next(r for r in config["connectors"][0]["references"] if r["reference"].startswith("Coverage/"))
    coverage["patient_id"] = str(uuid4())
    path = tmp_path / "synthetic-mismatched-coverage.json"; path.write_text(json.dumps(config))
    monkeypatch.setenv("PROVIDER_PREIDR_A01_CONFIG", str(path))
    response = submit_import(w)
    assert response.status_code == 201 and response.json()["intake_status"] == "REFERENCE_FAILED"
    assert w.client.post(w.base+f"/claim-intakes/{response.json()['intake_id']}/registration", json={}).status_code == 404


def test_independent_a02_result_uses_registered_snapshot(workflow):
    from uuid import UUID
    from backend.app.modules.provider_preidr.models import CanonicalClaim
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest
    from tests.support.independent_workflow import add_synthetic_adjudication
    w = workflow; receipt, canonical, _ = import_and_register(w)
    base = "/api/v1/provider-preidr/claim-intake-monitor"
    page = w.client.get(base)
    assert page.status_code == 200, page.text
    assert any(item["intake_id"] == canonical["intake_id"] for item in page.json()["items"])
    detail_path = base + "/" + canonical["intake_id"]
    detail = w.client.get(detail_path)
    assert detail.status_code == 200, detail.text
    assert detail.json()["intake"]["intake_status"] == "APPROVED"
    assert detail.json()["registrations"][0]["canonical_claim_id"] == canonical["canonical_claim_id"]
    assert not detail.json()["a02_ready"]
    assert "original_request" not in detail.json()["source_claim"]
    claim_path = w.base+f"/canonical-claims/{canonical['canonical_claim_id']}"
    assert w.client.post(claim_path+"/analysis").status_code == 409
    with w.scope.session() as db:
        record_id = add_synthetic_adjudication(db, db.get(CanonicalClaim, UUID(canonical["canonical_claim_id"])))
        db.commit()
    association = w.client.post(claim_path+"/remittance-associations",
                                json={"adjudication_record_id": str(record_id)})
    assert association.status_code == 200, association.text
    assert w.client.get(detail_path).json()["a02_ready"]
    response = w.client.post(claim_path+"/analysis")
    assert response.status_code == 200
    result = response.json()
    assert result["analysis_version"] == 1
    assert result["canonical_claim_hash"] == source_digest(canonical["claim"])
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import canonicalize_snapshot
    assert result["source_snapshot_hash"] == canonicalize_snapshot(result["source_snapshot"])[2]
    assert result["financial"]["allowed_amount_effective"] == "150.00"
    assert result["financial"]["paid_amount_effective"] == "100.00"
    replay = w.client.post(claim_path+"/analysis")
    assert replay.status_code == 200 and replay.json()["analysis_id"] == result["analysis_id"]


def test_import_permission_without_provider_membership_cannot_register(workflow):
    from backend.app.core.human_auth import create_access_token
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import AUTHORIZED_IMPORT_SOURCES
    w = workflow
    user, family, role = uuid4(), uuid4(), uuid4()
    with w.scope.session() as db:
        email = f"synthetic-importer-{user}@example.invalid"
        db.execute(text("INSERT INTO public.app_user(user_id,email,full_name,email_normalized,display_name,is_active) VALUES (:id,:email,'SYNTHETIC',:email,'SYNTHETIC',true)"), {"id": user, "email": email})
        db.execute(text("INSERT INTO public.app_role(role_id,code,description) VALUES (:id,:code,'Synthetic import-only role')"), {"id": role, "code": "SYNTH_"+uuid4().hex})
        db.execute(text("INSERT INTO public.app_role_permission(role_id,permission_id) SELECT :role,permission_id FROM public.app_permission WHERE code='claim:import'"), {"role": role})
        db.execute(text("INSERT INTO public.app_user_role(user_id,role_id) VALUES (:user,:role)"), {"user": user, "role": role})
        db.execute(text("INSERT INTO public.app_user_session(session_id,token_family_id,user_id,refresh_token_hash,csrf_token_hash,expires_at) VALUES (:sid,:fid,:id,:refresh,:csrf,:expires)"), {"sid": uuid4(), "fid": family, "id": user, "refresh": secrets.token_hex(32), "csrf": secrets.token_hex(32), "expires": datetime.now(timezone.utc)+timedelta(hours=1)})
        db.commit()
    token, _ = create_access_token(user, family)
    w.client.headers.update({"Authorization": f"Bearer {token}"})
    assert w.client.post(w.base+f"/claim-intakes/{uuid4()}/registration", json={}).status_code == 404


def test_engine_role_grants_match_append_only_contract(workflow):
    with workflow.scope.session() as db:
        exists = db.execute(text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='role_preidr_engine')")).scalar_one()
        assert exists, "Expected deployed application engine role is absent"
        for table in ("canonical_claim", "canonical_claim_analysis"):
            for privilege in ("SELECT", "INSERT"):
                assert db.execute(text("SELECT has_table_privilege('role_preidr_engine',:table,:privilege)"), {"table": "public."+table, "privilege": privilege}).scalar_one()
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not db.execute(text("SELECT has_table_privilege('role_preidr_engine',:table,:privilege)"), {"table": "public."+table, "privilege": privilege}).scalar_one()


def test_provider_lock_contention_is_rejected(record_property):
    target = load_disposable_postgres_target("a02_api")
    engine = create_verified_test_engine("a02_api")
    key = secrets.token_bytes(32)
    provider = uuid4()
    lock = int.from_bytes(hashlib.sha256(f"a01-intake:{provider}".encode()).digest()[:8], "big", signed=True)
    try:
        with engine.connect() as first, engine.connect() as second:
            with first.begin():
                first.execute(text("SET TRANSACTION READ ONLY"))
                verify_disposable_connection(first, target)
                before = fingerprint(first, key)
            t1, t2 = first.begin(), second.begin()
            try:
                verify_disposable_connection(first, target)
                verify_disposable_connection(second, target)
                first.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
                second.execute(text("SET LOCAL lock_timeout='100ms'"))
                with pytest.raises(DBAPIError) as error:
                    second.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
                assert error.value.orig.pgcode == "55P03"
            finally:
                t2.rollback(); t1.rollback()
            with first.begin():
                first.execute(text("SET TRANSACTION READ ONLY"))
                verify_disposable_connection(first, target)
                assert fingerprint(first, key) == before
        record_property("lock_contention", "PASS")
        record_property("outer_rollback", "PASS")
        record_property("fingerprint_equal", "true")
        record_property("controlled_connections", "2 identity-verified; no parallel HTTP")
    finally:
        engine.dispose()


def test_explicit_resource_revision_preserves_previous_registration(workflow):
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest
    w = workflow; receipt, original, _ = import_and_register(w)
    changed = dict(w.payload); changed["meta"] = {**changed["meta"], "versionId": "opaque-revision-B"}
    response = submit_import(w, changed)
    assert response.status_code == 201 and response.json()["intake_status"] == "DUPLICATE_REVIEW"
    queue = w.client.get(w.base+"/claim-intakes/duplicate-review")
    assert queue.status_code == 200
    assert any(row["intake_id"] == response.json()["intake_id"] for row in queue.json()["items"])
    url = w.base+f"/claim-intakes/{response.json()['intake_id']}/exception-review"
    assert w.client.post(url, json={"expected_previous_claim_id": str(uuid4())}).status_code == 409
    revised = w.client.post(url, json={"decision": "ACCEPT_REVISION", "expected_previous_claim_id": original["canonical_claim_id"], "reason": "Synthetic explicit revision review"})
    assert revised.status_code == 200
    result = w.client.get(w.base+f"/claim-intakes/{response.json()['intake_id']}/history").json()["registration"]
    assert result["registration_version"] == 2
    assert result["resource_version"] == "opaque-revision-B"
    assert result["supersedes_canonical_claim_id"] == original["canonical_claim_id"]
    assert result["canonical_claim_id"] != original["canonical_claim_id"]
    explorer = w.client.get("/api/v1/provider-preidr/registered-claims",
                            params={"search": original["source_claim_id"]})
    assert explorer.status_code == 200, explorer.text
    assert explorer.json()["total"] == 1
    row = explorer.json()["items"][0]
    assert row["canonical_claim_id"] == result["canonical_claim_id"]
    assert row["date_of_service"] == result["claim"]["date_of_service"]
    assert row["billed_amount"] == result["claim"]["billed_amount"]
    assert not row["a02_ready"]
    with w.scope.session() as db:
        old_hash = db.execute(text("SELECT source_payload_sha256 FROM public.canonical_claim WHERE canonical_claim_id=:id"), {"id": original["canonical_claim_id"]}).scalar_one()
        assert old_hash == source_digest(w.payload)
        assert db.execute(text("SELECT source_payload_sha256 FROM public.canonical_claim WHERE canonical_claim_id=:id"), {"id": result["canonical_claim_id"]}).scalar_one() == source_digest(changed)
        assert db.execute(text("SELECT registration_version FROM public.canonical_claim WHERE canonical_claim_id=:id"), {"id": original["canonical_claim_id"]}).scalar_one() == 1


def test_rejected_http_submission_preserves_exact_bytes_in_quarantine(workflow, monkeypatch, tmp_path):
    import base64
    w = workflow
    root = tmp_path / "private-quarantine"
    monkeypatch.setenv("PROVIDER_PREIDR_A01_QUARANTINE_ROOT", str(root))
    monkeypatch.setenv("PROVIDER_PREIDR_A01_QUARANTINE_RETENTION_DAYS", "1")
    body = ('{"source_system":"' + w.source + '","claim":{"resourceType":"Claim","id":"SYNTHETIC-BAD","item":[{"sequence":true}]}}').encode()
    response = w.client.post(w.base+"/claim-submissions", params={"source_system": w.source}, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    identifier = response.json()["detail"]["quarantine_id"]
    captured = json.loads((root / f"{identifier}.quarantine").read_text())
    assert base64.b64decode(captured["body_base64"]) == body
    assert captured["sha256"] == hashlib.sha256(body).hexdigest()
    with w.scope.session() as db:
        assert db.execute(text("SELECT count(*) FROM public.claim_intake WHERE provider_organization_id=:id"), {"id": w.provider}).scalar_one() == 0


def test_completed_analysis_line_count_is_enforced_at_commit(workflow, record_property):
    from copy import deepcopy
    from sqlalchemy import select, func
    from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
    from tests.support.a02_existing_schema import LINE_CONSTRAINT
    w = workflow
    with w.scope.session() as db:
        original = db.scalars(select(ClaimAnalysis).where(ClaimAnalysis.analysis_status == "COMPLETED")).first()
        assert original is not None, "Reviewed legacy completed analysis is required for this negative probe"
        values = {column.key: deepcopy(getattr(original, column.key)) for column in ClaimAnalysis.__table__.columns}
        condition = ClaimAnalysis.intake_id == original.intake_id if original.intake_id else ClaimAnalysis.dispute_claim_id == original.dispute_claim_id
        version = db.scalar(select(func.max(ClaimAnalysis.analysis_version)).where(condition))
        values.update(analysis_id=uuid4(), analysis_version=version+1, is_latest=False, created_at=datetime.now(timezone.utc))
        db.add(ClaimAnalysis(**values))  # deliberately no child analysis lines
        immediate_before = w.scope.evidence_counters["immediate"]
        with pytest.raises(DBAPIError) as failure:
            db.commit()
        assert failure.value.orig.pgcode == "23514"
        assert w.scope.evidence_counters["immediate"] == immediate_before+1
        db.rollback()
        db.execute(text(f"SET CONSTRAINTS {LINE_CONSTRAINT} DEFERRED"))
        assert w.scope.transaction.is_active
    record_property("negative_deferred_line_count", "PASS")


def test_delete_and_truncate_protection_with_savepoint_probes(record_property):
    """Expected-failure probes only; no cleanup and no committed test writes."""
    target = load_disposable_postgres_target("a02_api")
    engine = create_verified_test_engine("a02_api")
    key = secrets.token_bytes(32)
    try:
        with engine.connect() as c:
            with c.begin():
                c.execute(text("SET TRANSACTION READ ONLY"))
                verify_disposable_connection(c, target)
                verify_acceptance_schema(c)
                before = fingerprint(c, key)
            outer = c.begin()
            try:
                verify_disposable_connection(c, target)
                identifier = uuid4()
                c.execute(text("""INSERT INTO public.claim_intake
                    (intake_id,source_system,source_claim_id,raw_source,validation_result,intake_status)
                    VALUES (:id,'SYNTHETIC_TRIGGER_PROBE',:source,CAST(:raw AS jsonb),
                            CAST(:proof AS jsonb),'VALIDATION_FAILED')"""),
                    {"id": identifier, "source": "SYNTH-"+uuid4().hex,
                     "raw": json.dumps({"resourceType": "Claim"}),
                     "proof": json.dumps({"_a01_source": {"synthetic": True}})})
                for statement in ("DELETE FROM public.claim_intake WHERE intake_id=:id", "TRUNCATE public.claim_intake CASCADE"):
                    savepoint = c.begin_nested()
                    try:
                        with pytest.raises(DBAPIError) as failure:
                            c.execute(text(statement), {"id": identifier} if statement.startswith("DELETE") else {})
                        assert failure.value.orig.pgcode in {"23514", "P0001"}
                    finally:
                        savepoint.rollback()
                assert c.execute(text("SELECT count(*) FROM public.claim_intake WHERE intake_id=:id"), {"id": identifier}).scalar_one() == 1
            finally:
                outer.rollback()
                with c.begin():
                    c.execute(text("SET TRANSACTION READ ONLY"))
                    verify_disposable_connection(c, target)
                    assert fingerprint(c, key) == before
                record_property("outer_rollback", "PASS")
                record_property("fingerprint_equal", "true")
        record_property("delete_truncate_rejected", "PASS")
        record_property("outer_rollback", "PASS")
        record_property("fingerprint_equal", "true")
    finally:
        engine.dispose()




