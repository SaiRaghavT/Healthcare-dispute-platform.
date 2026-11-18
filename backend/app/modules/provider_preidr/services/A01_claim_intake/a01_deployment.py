"""Explicit, process-configured A01 trusted directory adapter.

No database layout is guessed and no reference URL is fetched. Operators supply
verified internal UUID mappings in a protected configuration file. Loading is
atomic; missing configuration leaves independent imports closed.
"""
import json
import os
from pathlib import Path
from threading import RLock
from uuid import UUID
from urllib.parse import urlsplit
from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.schemas.validation import (
    ReferenceDirectory, ReferenceCandidate, RelatedResourceCandidate,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import (
    SelectionPolicy, CONNECTOR_POLICIES, AUTHORIZED_IMPORT_SOURCES,
)


class TrustedReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str
    internal_id: UUID
    organization_type: str | None = None
    patient_id: UUID | None = None
    payer_organization_id: UUID | None = None
    is_active: bool
    period_start: str | None = None
    period_end: str | None = None


class Connector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_system: str = Field(min_length=1, max_length=80)
    provider_organization_id: UUID
    principal_ids: list[UUID] = Field(min_length=1)
    source_base_url: str
    identifier_systems: list[str] = Field(default_factory=list)
    service_systems: list[str] = Field(min_length=1)
    modifier_systems: list[str] = Field(default_factory=list)
    policy_version: str = Field(min_length=1)
    declared_fhir_release: str = "4.0.1"
    references: list[TrustedReference] = Field(min_length=1)


class Deployment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connectors: list[Connector]


_lock = RLock()
_loaded_path = None
_directories = {}


def load_configuration(path):
    """Called by application startup or explicitly by deployment tooling."""
    config = Deployment.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    policies, bindings, directories = {}, {}, {}
    for connector in config.connectors:
        source = connector.source_system
        if source != source.strip() or source in policies:
            raise ValueError("Connector namespaces must be unique and whitespace-free")
        base = urlsplit(connector.source_base_url)
        if base.scheme not in {"https", "http"} or not base.netloc or base.username or base.password or base.query or base.fragment:
            raise ValueError("Invalid trusted FHIR source base")
        directory = ReferenceDirectory(source_base_url=connector.source_base_url.rstrip("/"),
            source_system=source, provider_organization_id=connector.provider_organization_id, trusted_scope=True)
        provider_found = False
        seen = set()
        for record in connector.references:
            if record.reference in seen:
                raise ValueError("Duplicate trusted reference")
            seen.add(record.reference)
            from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import _extract_external_id
            reference_path = urlsplit(record.reference)
            if reference_path.netloc and not record.reference.startswith(directory.source_base_url + "/"):
                raise ValueError("Trusted reference is outside its configured source")
            segments = reference_path.path.strip("/").split("/")
            if "_history" in segments:
                segments = segments[:segments.index("_history")]
            if len(segments) < 2 or reference_path.query or reference_path.fragment:
                raise ValueError("Invalid trusted reference syntax")
            kind = segments[-2]
            if kind not in {"Patient", "Organization", "Coverage", "Condition", "DocumentReference"} or not _extract_external_id(record.reference, kind):
                raise ValueError("Unsupported trusted reference")
            external = _extract_external_id(record.reference, kind)
            if kind == "Patient":
                directory.patients.setdefault(external, []).append(ReferenceCandidate(entity_id=record.internal_id, is_active=record.is_active))
            elif kind == "Organization":
                directory.organizations.setdefault(external, []).append(ReferenceCandidate(entity_id=record.internal_id,
                    is_active=record.is_active, organization_type=record.organization_type))
                provider_found |= record.internal_id == connector.provider_organization_id and record.organization_type == "PROVIDER" and record.is_active
            else:
                if record.patient_id is None:
                    raise ValueError("Related resources require an explicit patient binding")
                directory.related_resources[record.reference] = [RelatedResourceCandidate(
                    entity_id=record.internal_id, provider_organization_id=connector.provider_organization_id,
                    patient_id=record.patient_id, payer_organization_id=record.payer_organization_id,
                    source_system=source, is_active=record.is_active,
                    period_start=record.period_start, period_end=record.period_end)]
        if not provider_found:
            raise ValueError("Connector requires an active matching provider organization")
        directories[source] = directory
        policies[source] = SelectionPolicy(identifier_systems=tuple(connector.identifier_systems),
            service_systems=tuple(connector.service_systems), modifier_systems=tuple(connector.modifier_systems),
            version=connector.policy_version, declared_fhir_release=connector.declared_fhir_release)
        for principal in connector.principal_ids:
            bindings.setdefault(str(principal), set()).add(source)
    with _lock:
        CONNECTOR_POLICIES.clear(); CONNECTOR_POLICIES.update(policies)
        AUTHORIZED_IMPORT_SOURCES.clear(); AUTHORIZED_IMPORT_SOURCES.update({k: frozenset(v) for k, v in bindings.items()})
        _directories.clear(); _directories.update(directories)


def ensure_configuration():
    """Read only the explicitly named file; never discover or read .env."""
    global _loaded_path
    path = os.environ.get("PROVIDER_PREIDR_A01_CONFIG")
    if path is None:
        return
    with _lock:
        if path != _loaded_path:
            load_configuration(path)
            _loaded_path = path


def trusted_directory(source_system):
    ensure_configuration()
    with _lock:
        directory = _directories.get(source_system)
        return directory.model_copy(deep=True) if directory else None


def configured_sources():
    """Return source namespaces and tenant ownership without exposing configuration secrets."""
    ensure_configuration()
    with _lock:
        return {source: directory.provider_organization_id
                for source, directory in _directories.items()}
