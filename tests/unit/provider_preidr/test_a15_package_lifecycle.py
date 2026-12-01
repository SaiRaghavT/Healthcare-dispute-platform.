from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.core.human_auth import get_current_principal
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import EvidenceStage
from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import ClaimFinancials
from backend.app.modules.provider_preidr.agents.a15_idr_preparation import router
from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import VerifiedIdrExhibit
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_checklist import (
    CHECKLIST_VERSION, get_evidence_checklist,
)
from backend.app.modules.provider_preidr.services.A15_idr_preparation import export, service
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context


ROOT = "/api/v1/provider-preidr/idr-preparation/packages"


@pytest.fixture
def a15(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        connection.exec_driver_sql("""
            CREATE TABLE public.idr_packages (
                organization_id TEXT, package_id TEXT, version INTEGER, created_by TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP, manifest_sha256 TEXT, draft JSON,
                PRIMARY KEY (organization_id, package_id, version)
            )
        """)
        connection.exec_driver_sql("""
            CREATE TABLE public.idr_package_signoffs (
                organization_id TEXT, package_id TEXT, version INTEGER, reviewer_id TEXT,
                reviewed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (organization_id, package_id, version),
                FOREIGN KEY (organization_id, package_id, version) REFERENCES idr_packages
            )
        """)
        connection.exec_driver_sql("""
            CREATE TABLE public.idr_package_handoffs (
                organization_id TEXT, package_id TEXT, version INTEGER, released_by TEXT,
                released_at DATETIME DEFAULT CURRENT_TIMESTAMP, bundle_sha256 TEXT,
                PRIMARY KEY (organization_id, package_id, version),
                FOREIGN KEY (organization_id, package_id, version) REFERENCES idr_package_signoffs
            )
        """)

    def session():
        with Session(engine) as db:
            yield db

    org, user, dispute, claim, document = (uuid4() for _ in range(5))
    contents = b"synthetic exhibit"
    exhibit = {
        "document_id": str(document), "document_version": 1, "sha256": sha256(contents).hexdigest(),
    }
    payload = {
        "dispute_id": str(dispute), "consolidation_id": str(uuid4()), "consolidation_version": 1,
        "eligibility_determination_id": str(uuid4()), "deadline_assessment_id": str(uuid4()),
        "evidence_assessment_id": str(uuid4()), "exhibits": [exhibit],
    }
    financials = ClaimFinancials(
        reference={
            "claim_id": claim, "analysis_id": uuid4(), "analysis_version": 1,
            "assessment_id": uuid4(), "assessment_version": 1, "source_snapshot_hash": "a" * 64,
        },
        billed="125.25", allowed="100.25", paid="75.25", potential_underpayment="25.00",
        underpayment_lines=(),
    )
    rows = [
        SimpleNamespace(
            dispute_id=dispute, stage=EvidenceStage.INITIATION.value, checklist_version=CHECKLIST_VERSION,
            review_id=uuid4(), requirement_code=requirement.requirement_code, decision="SATISFIED",
            reviewer_user_id=user, reviewed_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
            source_references=[{"document_id": str(document)}],
        )
        for requirement in get_evidence_checklist(stage=EvidenceStage.INITIATION)
        if requirement.blocks_readiness
    ]
    consolidation = SimpleNamespace(version=1, result=SimpleNamespace(
        organization_id=org, currency="USD", claims=(financials,),
    ))
    monkeypatch.setattr(service, "get_consolidation", lambda *args, **kwargs: consolidation)
    monkeypatch.setattr(service, "check_consolidation_freshness", lambda *args, **kwargs: SimpleNamespace(status="CURRENT"))
    monkeypatch.setattr(service, "verify_federal_idr_window", lambda *args, **kwargs: {
        "checked_on": date(2026, 11, 30), "filing_window_start": date(2026, 11, 30),
        "filing_window_end": date(2026, 12, 3), "eligibility_rule_version": "test-a05",
        "deadline_rule_version": "test-a06",
    })
    monkeypatch.setattr(service.EvidenceReviewRepository, "find_by_assessment", lambda *args, **kwargs: rows)
    monkeypatch.setattr(router, "require_active_dispute_party", lambda **kwargs: None)
    monkeypatch.setattr(service, "verify_exhibits", lambda db, *, references, **kwargs: (
        tuple(VerifiedIdrExhibit(reference=reference, size_bytes=len(contents)) for reference in references), (),
    ))
    monkeypatch.setattr(export, "read_verified_exhibit", lambda *args, **kwargs: (contents, "application/pdf"))
    context = SimpleNamespace(
        organization_id=org, permissions={"underpayment:view", "underpayment:execute", "idr:review"},
        payload=payload, rows=rows, consolidation=consolidation,
    )
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1/provider-preidr")
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(permissions=context.permissions)
    app.dependency_overrides[get_provider_context] = lambda: ProviderContext(context.organization_id, user)
    with TestClient(app) as client:
        context.client = client
        yield context
    engine.dispose()


def test_package_approval_export_handoff_and_revision(a15):
    client = a15.client
    created = client.post(ROOT, json=a15.payload)
    assert created.status_code == 201, created.text
    package = created.json()
    root = f"{ROOT}/{package['package_id']}/versions"
    version = f"{root}/1"
    approval = {"manifest_sha256": package["manifest_sha256"], "complete_checklist_and_exhibits_reviewed": True}

    assert client.get(f"{version}/export").status_code == 409
    assert client.post(f"{version}/sign-off", json=approval | {"manifest_sha256": "0" * 64}).status_code == 409
    a15.permissions.remove("idr:review")
    assert client.post(f"{version}/sign-off", json=approval).status_code == 403
    a15.permissions.add("idr:review")

    approved = client.post(f"{version}/sign-off", json=approval)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
    assert client.post(f"{version}/sign-off", json=approval).json() == approved.json()
    exported = client.get(f"{version}/export")
    assert exported.status_code == 200, exported.text
    digest = sha256(exported.content).hexdigest()
    assert exported.headers["X-A15-Bundle-SHA256"] == digest
    assert client.get(f"{version}/export").content == exported.content
    with ZipFile(BytesIO(exported.content)) as archive:
        assert sha256(archive.read("manifest.json")).hexdigest() == package["manifest_sha256"]
        exhibit = next(name for name in archive.namelist() if name.startswith("exhibits/"))
        assert sha256(archive.read(exhibit)).hexdigest() == a15.payload["exhibits"][0]["sha256"]

    handoff = f"{version}/handoff"
    assert client.post(handoff, json={"bundle_sha256": "0" * 64}).status_code == 409
    released = client.post(handoff, json={"bundle_sha256": digest})
    assert released.status_code == 200, released.text
    assert released.json()["handoff"]["bundle_sha256"] == digest
    assert client.post(handoff, json={"bundle_sha256": digest}).json() == released.json()

    a15.consolidation.version = 2
    assert client.get(f"{version}/export").status_code == 409
    assert client.post(f"{version}/sign-off", json=approval).status_code == 409
    a15.consolidation.version = 1

    revised = client.post(root, json=a15.payload | {"expected_version": 1})
    assert revised.status_code == 201, revised.text
    assert revised.json()["version"] == 2
    assert revised.json()["sign_off"] is None
    assert client.post(root, json=a15.payload | {"expected_version": 1}).status_code == 409
    assert client.get(f"{version}/export").status_code == 409
    assert client.get(version).json() == released.json()

    a15.organization_id = uuid4()
    assert client.get(version).status_code == 404
    assert client.post(f"{version}/sign-off", json=approval).status_code == 404
    assert client.post(handoff, json={"bundle_sha256": digest}).status_code == 404


def test_package_requires_complete_current_initiation_reviews(a15):
    client = a15.client
    row = a15.rows.pop()
    created = client.post(ROOT, json=a15.payload)
    assert created.status_code == 201, created.text
    package = created.json()
    assert package["draft"]["unresolved_deficiencies"] == [f"Obtain an A10 review for {row.requirement_code}."]
    approval = {"manifest_sha256": package["manifest_sha256"], "complete_checklist_and_exhibits_reviewed": True}
    assert client.post(f"{ROOT}/{package['package_id']}/versions/1/sign-off", json=approval).status_code == 409

    row.stage = EvidenceStage.OFFER_SUBMISSION.value
    a15.rows.append(row)
    assert client.post(ROOT, json=a15.payload).status_code == 409
    a15.consolidation.version = 2
    rejected = client.post(ROOT, json=a15.payload)
    assert rejected.status_code == 409
    assert "latest A12" in rejected.json()["detail"]
    assert client.post(ROOT, json=a15.payload | {"consolidation_version": 0}).status_code == 422
