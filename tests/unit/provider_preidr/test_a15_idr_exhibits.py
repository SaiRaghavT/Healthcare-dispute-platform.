from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import (
    ExhibitReference, PrepareIdrPackageRequest,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.checksum import calculate_sha256
from backend.app.modules.provider_preidr.services.A15_idr_preparation.exhibits import verify_exhibits


@pytest.mark.parametrize("condition", ["verified", "scope", "checksum", "tampered", "missing", "outside_storage", "stale_review"])
def test_a15_only_includes_verified_scoped_document_bytes(condition, tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_STORAGE_PATH", str(tmp_path))
    original = b"synthetic A15 exhibit"
    stored = b"x" * len(original) if condition == "tampered" else original
    if condition != "missing":
        (tmp_path / "test.pdf").write_bytes(stored)
    org, claim, dispute, document = [uuid4() for _ in range(4)]
    reference = ExhibitReference(document_id=document, document_version=2, sha256=calculate_sha256(original))
    row = SimpleNamespace(
        storage_uri="../outside.pdf" if condition == "outside_storage" else "test.pdf",
        content_sha256="0" * 64 if condition == "checksum" else reference.sha256,
        file_size_bytes=len(original),
        mime_type="application/pdf",
        created_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    db = Mock()
    db.execute.return_value.one_or_none.return_value = None if condition == "scope" else row
    exhibits, issues = verify_exhibits(
        db, references=(reference,), organization_id=org, claim_id=claim, dispute_id=dispute,
        review_dates={document: datetime(2026, 11, 29, tzinfo=timezone.utc)} if condition == "stale_review" else None,
    )
    filters = db.execute.call_args.args[1]
    assert (filters["organization_id"], filters["claim_id"], filters["dispute_id"], filters["version"]) == (
        org, str(claim), dispute, 2,
    )
    if condition == "verified":
        assert exhibits[0].reference == reference and exhibits[0].size_bytes == len(original)
        assert not issues
    else:
        assert not exhibits and len(issues) == 1
        if condition == "stale_review":
            assert "requires a new A10 review" in issues[0]


def test_a15_rejects_two_versions_of_the_same_exhibit():
    document = uuid4()
    with pytest.raises(ValidationError, match="one exhibit version"):
        PrepareIdrPackageRequest(
            dispute_id=uuid4(), consolidation_id=uuid4(), consolidation_version=1,
            eligibility_determination_id=uuid4(), deadline_assessment_id=uuid4(),
            exhibits=tuple(ExhibitReference(document_id=document, document_version=version, sha256="a" * 64)
                           for version in (1, 2)),
        )


def test_exhibit_becomes_unavailable_after_a_newer_version_is_added(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_STORAGE_PATH", str(tmp_path))
    contents = b"synthetic exhibit"
    (tmp_path / "exhibit.pdf").write_bytes(contents)
    digest = calculate_sha256(contents)
    org, claim, dispute, document = (uuid4() for _ in range(4))
    reference = ExhibitReference(document_id=document, document_version=1, sha256=digest)
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        connection.exec_driver_sql("CREATE TABLE public.document (document_id, organization_id, dispute_id)")
        connection.exec_driver_sql("""
            CREATE TABLE public.document_version (
                document_id, version_number, storage_uri, content_sha256, file_size_bytes, mime_type, metadata, created_at
            )
        """)
        connection.exec_driver_sql("INSERT INTO public.document VALUES (?, ?, ?)", tuple(map(str, (document, org, dispute))))
        connection.exec_driver_sql(
            "INSERT INTO public.document_version VALUES (?, 1, 'exhibit.pdf', ?, ?, 'application/pdf', json_object('claim_id', ?), NULL)",
            (str(document), digest, len(contents), str(claim)),
        )
        db = Mock()
        db.execute.side_effect = lambda statement, params: connection.execute(
            statement, {key: str(value) if key != "version" else value for key, value in params.items()},
        )
        scope = {"references": (reference,), "organization_id": org, "claim_id": claim, "dispute_id": dispute}
        exhibits, deficiencies = verify_exhibits(db, **scope)
        assert len(exhibits) == 1 and not deficiencies
        exhibits, deficiencies = verify_exhibits(
            db, **scope, review_dates={document: datetime(2026, 11, 29, tzinfo=timezone.utc)},
        )
        assert not exhibits and "requires a new A10 review" in deficiencies[0]

        connection.exec_driver_sql("INSERT INTO public.document_version (document_id, version_number) VALUES (?, 2)", (str(document),))
        exhibits, deficiencies = verify_exhibits(db, **scope)
        assert not exhibits and len(deficiencies) == 1
    engine.dispose()
