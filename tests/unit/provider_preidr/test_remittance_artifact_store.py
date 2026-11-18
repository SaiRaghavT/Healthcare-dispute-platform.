import hashlib

import pytest

from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import (
    ArtifactAuthorizationError,
    LocalProtectedArtifactStore,
)


X12 = b"ISA*00*          *00*          *ZZ*SENDER          *ZZ*RECEIVER        *260101*1200*^*00501*000000001*0*T*:~"


def test_artifact_store_preserves_original_bytes_and_is_content_addressed(tmp_path):
    store = LocalProtectedArtifactStore(tmp_path / "private", max_file_bytes=2048)
    artifact = store.store(X12, filename="remit.835", content_type="application/edi-x12")
    assert artifact.content_sha256 == hashlib.sha256(X12).hexdigest()
    assert store.exists(artifact)
    assert artifact.storage_key == f"{artifact.content_sha256[:2]}/{artifact.content_sha256}.x12"
    assert artifact.artifact_id == store.store(X12, filename="remit.x12").artifact_id


def test_artifact_read_requires_authorized_backend_actor(tmp_path):
    store = LocalProtectedArtifactStore(tmp_path / "private")
    artifact = store.store(X12, filename="remit.x12")
    with pytest.raises(ArtifactAuthorizationError):
        store.read(artifact, actor_id="client-a")

    authorized = LocalProtectedArtifactStore(
        tmp_path / "private", authorizer=lambda actor, artifact_id: actor == "review-client" and artifact_id == artifact.artifact_id
    )
    assert authorized.read(artifact, actor_id="review-client") == X12


def test_artifact_read_and_exists_detect_modified_stored_bytes(tmp_path):
    store = LocalProtectedArtifactStore(tmp_path / "private")
    artifact = store.store(X12, filename="remit.x12")
    target = store.root / artifact.storage_key
    target.write_bytes(X12 + b"tampered")

    assert store.exists(artifact) is False
    authorized = LocalProtectedArtifactStore(
        tmp_path / "private", authorizer=lambda _actor, _artifact_id: True
    )
    with pytest.raises(RuntimeError, match="integrity"):
        authorized.read(artifact, actor_id="backend-worker")


@pytest.mark.parametrize(
    "filename,content,content_type",
    [
        ("../outside.x12", X12, "application/edi-x12"),
        (r"..\outside.x12", X12, "application/edi-x12"),
        ("claim.pdf", X12, "application/edi-x12"),
        ("remit.x12", b"not edi", "application/edi-x12"),
        ("remit.x12", X12, "application/pdf"),
    ],
)
def test_artifact_store_rejects_unsafe_or_unsupported_inputs(tmp_path, filename, content, content_type):
    store = LocalProtectedArtifactStore(tmp_path / "private")
    with pytest.raises(ValueError):
        store.store(content, filename=filename, content_type=content_type)


def test_artifact_store_enforces_size_and_public_path_restrictions(tmp_path):
    with pytest.raises(ValueError, match="public/static"):
        LocalProtectedArtifactStore(tmp_path / "public" / "static" / "x12")
    store = LocalProtectedArtifactStore(tmp_path / "private", max_file_bytes=20)
    with pytest.raises(ValueError, match="maximum size"):
        store.store(X12, filename="remit.x12")
