"""Persistence and repository layer for Agent A05: Federal IDR Eligibility Engine.

Manages durable PostgreSQL storage, deduplication via input hashing,
strict tenant isolation, and historical retrieval for statutory eligibility determinations.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from sqlalchemy import desc, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    NetworkStatus,
    SavedIdrEligibilityDetermination,
    ServiceType,
    StatutoryRegime,
)
from backend.app.modules.provider_preidr.models.idr_eligibility_determination import (
    IdrEligibilityDeterminationRecord,
)

logger = logging.getLogger(__name__)


def compute_eligibility_input_hash(request: A05EligibilityRequest) -> str:
    """
    Compute deterministic SHA256 input hash for statutory IDR eligibility request.
    
    Guarantees idempotency: identical legal and clinical facts map to the exact same hash.
    Any change in coverage, network status, place of service, waiver, or state yields a new hash.
    """
    cov_val = (
        request.coverage_type.value
        if hasattr(request.coverage_type, "value")
        else str(request.coverage_type)
    )
    net_val = (
        request.network_status.value
        if hasattr(request.network_status, "value")
        else str(request.network_status)
    )
    svc_val = (
        request.service_category.value
        if hasattr(request.service_category, "value")
        else (str(request.service_category) if request.service_category else None)
    )

    raw_payload = {
        "claim_id": str(request.claim_id),
        "organization_id": str(request.organization_id) if request.organization_id else "",
        "coverage_type": cov_val.strip().upper(),
        "network_status": net_val.strip().upper(),
        "place_of_service": str(request.place_of_service).strip(),
        "dispute_filing_date": request.dispute_filing_date.isoformat() if request.dispute_filing_date else None,
        "service_category": svc_val,
        "facility_network_status": (request.facility_network_status or "").strip().upper(),
        "provider_specialty": (request.provider_specialty or "").strip().upper(),
        "state_of_service": (request.state_of_service or "").strip().upper(),
        "notice_and_consent_given": bool(request.notice_and_consent_given),
        "procedure_codes": sorted(request.procedure_codes or []),
        "date_of_service": str(request.date_of_service) if request.date_of_service else None,
        "billed_amount": str(request.billed_amount) if request.billed_amount is not None else None,
        "allowed_amount": str(request.allowed_amount) if request.allowed_amount is not None else None,
        "paid_amount": str(request.paid_amount) if request.paid_amount is not None else None,
    }
    reviewed_source = getattr(request, "reviewed_source_reference", None)
    if reviewed_source is not None:
        raw_payload["notice_and_consent_given"] = request.notice_and_consent_given
        raw_payload["reviewed_source_reference"] = reviewed_source
        raw_payload["reviewer_id"] = str(request.reviewer_id)
        if request.source_document_id:
            raw_payload["source_document_id"] = str(request.source_document_id)
            raw_payload["source_document_sha256"] = request.source_document_sha256
    encoded = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class IdrEligibilityRepository:
    """Repository managing tenant-isolated Federal IDR eligibility determinations."""

    def __init__(self, db_session: Optional[Session] = None) -> None:
        self._db: Optional[Session] = db_session
        # In-memory tenant-isolated store: {org_id: {determination_id: SavedIdrEligibilityDetermination}}
        self._memory_by_id: Dict[str, Dict[str, SavedIdrEligibilityDetermination]] = {}
        # In-memory index: {org_id: {claim_id: {input_hash: SavedIdrEligibilityDetermination}}}
        self._memory_by_hash: Dict[str, Dict[str, Dict[str, SavedIdrEligibilityDetermination]]] = {}

    def save_determination(
        self,
        request: A05EligibilityRequest,
        result: A05Output,
        db: Optional[Session] = None,
        *,
        require_database: bool = False,
    ) -> SavedIdrEligibilityDetermination:
        """
        Persist a statutory eligibility determination with deduplication and tenant isolation.
        
        Reviewed workspace saves reuse an identical latest result. Returning to
        previously reviewed facts appends a new result so reloads show the latest review.
        The workspace caller holds the canonical claim row lock.
        """
        session = db or self._db
        if require_database and session is None:
            raise ValueError("A database session is required to save this determination.")
        org_id = request.organization_id or result.provider_organization_id or UUID("11111111-1111-4111-8111-111111111111")
        claim_id = request.claim_id
        input_hash = compute_eligibility_input_hash(request)
        
        # Ensure output reflects the organization context
        result.provider_organization_id = org_id

        # In-memory check first
        org_str = str(org_id)
        claim_str = str(claim_id)
        if not require_database and org_str in self._memory_by_hash:
            if claim_str in self._memory_by_hash[org_str]:
                if input_hash in self._memory_by_hash[org_str][claim_str]:
                    return self._memory_by_hash[org_str][claim_str][input_hash]

        saved = None
        if session:
            try:
                raw_input_data = request.model_dump(mode="json")
                if require_database:
                    record = IdrEligibilityDeterminationRecord
                    latest = session.execute(
                        select(record).where(
                            record.provider_organization_id == org_id,
                            record.claim_id == claim_id,
                        ).order_by(desc(record.created_at), desc(record.determination_id)).limit(1)
                    ).scalar_one_or_none()
                    if latest is not None:
                        if (
                            latest.raw_input == raw_input_data
                            and latest.claim_version == result.claim_version
                            and latest.rule_version == result.rule_version
                        ):
                            saved = self._record_to_saved(latest)
                            session.commit()
                            return saved
                        input_hash = hashlib.sha256(
                            f"{latest.determination_id}:{input_hash}".encode("utf-8")
                        ).hexdigest()
                regime_str = (
                    result.statutory_regime.value
                    if hasattr(result.statutory_regime, "value")
                    else str(result.statutory_regime)
                )
                service_str = (
                    result.service_type.value
                    if hasattr(result.service_type, "value")
                    else str(result.service_type)
                )
                coverage_str = (
                    result.coverage_type.value
                    if hasattr(result.coverage_type, "value")
                    else str(result.coverage_type)
                )

                stmt = (
                    insert(IdrEligibilityDeterminationRecord)
                    .values(
                        determination_id=result.determination_id,
                        provider_organization_id=org_id,
                        claim_id=claim_id,
                        input_hash=input_hash,
                        claim_version=result.claim_version,
                        is_eligible=result.is_eligible,
                        status=result.status,
                        statutory_regime=regime_str,
                        service_type=service_str,
                        coverage_type=coverage_str,
                        federal_admin_fee=result.federal_admin_fee,
                        state_specified_process_name=result.state_specified_process_name,
                        eligibility_rationale=result.eligibility_rationale,
                        exclusion_reasons=result.exclusion_reasons,
                        missing_evidence_required=result.missing_evidence_required,
                        evaluated_facts=result.evaluated_facts,
                        unresolved_facts=result.unresolved_facts,
                        estimated_entity_fee_range=result.estimated_entity_fee_range,
                        rule_version=result.rule_version,
                        confidence=result.confidence,
                        raw_input=raw_input_data,
                    )
                    .on_conflict_do_nothing(constraint="uq_a05_determination_tenant_claim_input")
                )
                if require_database:
                    stmt = stmt.values(created_at=func.clock_timestamp())
                session.execute(stmt)
                session.commit()

                # Retrieve persisted row (handles both fresh insert and duplicate replay)
                row = session.execute(
                    select(IdrEligibilityDeterminationRecord).where(
                        IdrEligibilityDeterminationRecord.provider_organization_id == org_id,
                        IdrEligibilityDeterminationRecord.claim_id == claim_id,
                        IdrEligibilityDeterminationRecord.input_hash == input_hash,
                    )
                ).scalar_one()

                saved = self._record_to_saved(row)
            except Exception as exc:
                session.rollback()
                if require_database:
                    raise
                logger.warning(f"Could not persist eligibility determination to PostgreSQL (falling back to memory): {exc}")

        if saved is None:
            saved = SavedIdrEligibilityDetermination(
                determination_id=result.determination_id,
                claim_id=claim_id,
                provider_organization_id=org_id,
                input_hash=input_hash,
                claim_version=result.claim_version,
                created_at=datetime.now(timezone.utc),
                result=result,
            )

        # Index in memory store
        self._memory_by_id.setdefault(org_str, {})[str(saved.determination_id)] = saved
        self._memory_by_hash.setdefault(org_str, {}).setdefault(claim_str, {})[input_hash] = saved

        return saved

    def get_by_id(
        self,
        organization_id: UUID,
        determination_id: UUID,
        db: Optional[Session] = None,
    ) -> Optional[SavedIdrEligibilityDetermination]:
        """Retrieve determination by ID with strict tenant isolation."""
        session = db or self._db
        org_str = str(organization_id)
        det_str = str(determination_id)

        if session:
            try:
                row = session.execute(
                    select(IdrEligibilityDeterminationRecord).where(
                        IdrEligibilityDeterminationRecord.provider_organization_id == organization_id,
                        IdrEligibilityDeterminationRecord.determination_id == determination_id,
                    )
                ).scalar_one_or_none()
                if row:
                    return self._record_to_saved(row)
            except Exception as exc:
                session.rollback()
                logger.warning(f"PostgreSQL query failed, falling back to memory: {exc}")

        return self._memory_by_id.get(org_str, {}).get(det_str)

    def get_latest_for_claim(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Session] = None,
    ) -> Optional[SavedIdrEligibilityDetermination]:
        """Retrieve latest determination for a claim within tenant."""
        session = db or self._db
        if session:
            try:
                row = session.execute(
                    select(IdrEligibilityDeterminationRecord)
                    .where(
                        IdrEligibilityDeterminationRecord.provider_organization_id == organization_id,
                        IdrEligibilityDeterminationRecord.claim_id == claim_id,
                    )
                    .order_by(desc(IdrEligibilityDeterminationRecord.created_at), desc(IdrEligibilityDeterminationRecord.determination_id))
                ).scalars().first()
                if row:
                    return self._record_to_saved(row)
            except Exception as exc:
                session.rollback()
                logger.warning(f"PostgreSQL query failed, falling back to memory: {exc}")

        org_str = str(organization_id)
        claim_str = str(claim_id)
        claim_items = self._memory_by_hash.get(org_str, {}).get(claim_str, {})
        if not claim_items:
            return None
        return sorted(claim_items.values(), key=lambda x: x.created_at, reverse=True)[0]

    def list_for_claim(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Session] = None,
        limit: int = 20,
    ) -> List[SavedIdrEligibilityDetermination]:
        """List historical determinations for a claim within tenant in reverse chronological order."""
        session = db or self._db
        if session:
            try:
                rows = session.execute(
                    select(IdrEligibilityDeterminationRecord)
                    .where(
                        IdrEligibilityDeterminationRecord.provider_organization_id == organization_id,
                        IdrEligibilityDeterminationRecord.claim_id == claim_id,
                    )
                    .order_by(desc(IdrEligibilityDeterminationRecord.created_at))
                    .limit(limit)
                ).scalars().all()
                if rows:
                    return [self._record_to_saved(r) for r in rows]
            except Exception as exc:
                session.rollback()
                logger.warning(f"PostgreSQL query failed, falling back to memory: {exc}")

        org_str = str(organization_id)
        claim_str = str(claim_id)
        claim_items = self._memory_by_hash.get(org_str, {}).get(claim_str, {})
        sorted_items = sorted(claim_items.values(), key=lambda x: x.created_at, reverse=True)
        return sorted_items[:limit]

    def _record_to_saved(self, row: IdrEligibilityDeterminationRecord) -> SavedIdrEligibilityDetermination:
        output = A05Output(
            determination_id=row.determination_id,
            claim_id=row.claim_id,
            provider_organization_id=row.provider_organization_id,
            claim_version=row.claim_version,
            agent_id="A05_FEDERAL_IDR_ELIGIBILITY",
            run_id=row.determination_id,
            is_eligible=row.is_eligible,
            status=row.status,
            statutory_regime=StatutoryRegime(row.statutory_regime),
            service_type=ServiceType(row.service_type),
            coverage_type=CoverageType(row.coverage_type),
            federal_admin_fee=row.federal_admin_fee,
            estimated_entity_fee_range=row.estimated_entity_fee_range or {},
            eligibility_rationale=row.eligibility_rationale or [],
            exclusion_reasons=row.exclusion_reasons or [],
            missing_evidence_required=row.missing_evidence_required or [],
            state_specified_process_name=row.state_specified_process_name,
            evaluated_facts=row.evaluated_facts or {},
            unresolved_facts=row.unresolved_facts or [],
            confidence=row.confidence,
            rule_version=row.rule_version,
            executed_at=row.created_at,
            execution_status="COMPLETED",
        )

        return SavedIdrEligibilityDetermination(
            determination_id=row.determination_id,
            claim_id=row.claim_id,
            provider_organization_id=row.provider_organization_id,
            input_hash=row.input_hash,
            claim_version=row.claim_version,
            created_at=row.created_at,
            result=output,
        )


# Global singleton instance
a05_repository = IdrEligibilityRepository()
