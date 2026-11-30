"""Persistence and repository layer for Agent A04: CARC/RARC Intelligence.

Manages durable PostgreSQL storage, deduplication via input hashing,
strict tenant isolation, and historical retrieval for claim denial/adjustment analyses.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.code_catalog import (
    normalize_code,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04Output,
    CarcRarcInterpretationRequest,
    SavedCarcRarcAssessment,
)
from backend.app.modules.provider_preidr.models.carc_rarc_assessment import (
    CarcRarcAssessmentRecord,
)

logger = logging.getLogger(__name__)


def compute_carc_rarc_input_hash(request: CarcRarcInterpretationRequest) -> str:
    """
    Compute deterministic SHA256 input hash for CARC/RARC interpretation request.
    
    Guarantees idempotency: identical inputs map to the exact same hash.
    Any change in codes, procedure code, clinical summary, or financials yields a new hash.
    """
    norm_carcs = sorted([normalize_code(c) for c in (request.carc_codes or []) if c])
    norm_rarcs = sorted([normalize_code(r) for r in (request.rarc_codes or []) if r])
    
    raw_payload = {
        "claim_id": str(request.claim_id),
        "organization_id": str(request.organization_id) if request.organization_id else "",
        "carc_codes": norm_carcs,
        "rarc_codes": norm_rarcs,
        "procedure_code": (request.procedure_code or "").strip().upper(),
        "billed_amount": str(request.billed_amount) if request.billed_amount is not None else None,
        "allowed_amount": str(request.allowed_amount) if request.allowed_amount is not None else None,
        "paid_amount": str(request.paid_amount) if request.paid_amount is not None else None,
        "clinical_summary": (request.clinical_summary or "").strip(),
        "line_items": request.line_items or [],
    }
    encoded = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class CarcRarcAssessmentRepository:
    """Repository managing tenant-isolated CARC/RARC assessments."""

    def __init__(self, db_session: Optional[Session] = None) -> None:
        self._db: Optional[Session] = db_session
        # In-memory tenant-isolated store: {org_id: {assessment_id: SavedCarcRarcAssessment}}
        self._memory_by_id: Dict[str, Dict[str, SavedCarcRarcAssessment]] = {}
        # In-memory index: {org_id: {claim_id: {input_hash: SavedCarcRarcAssessment}}}
        self._memory_by_hash: Dict[str, Dict[str, Dict[str, SavedCarcRarcAssessment]]] = {}

    def save_assessment(
        self,
        request: CarcRarcInterpretationRequest,
        result: A04Output,
        db: Optional[Session] = None,
    ) -> SavedCarcRarcAssessment:
        """
        Persist a CARC/RARC assessment with deduplication and tenant isolation.
        
        If an identical assessment already exists for this tenant and claim,
        the existing record is returned without duplicating rows.
        """
        session = db or self._db
        org_id = request.organization_id or result.provider_organization_id or UUID("11111111-1111-4111-8111-111111111111")
        claim_id = request.claim_id
        input_hash = compute_carc_rarc_input_hash(request)
        
        # Ensure output reflects the organization context
        result.provider_organization_id = org_id

        # In-memory check first
        org_str = str(org_id)
        claim_str = str(claim_id)
        if org_str in self._memory_by_hash:
            if claim_str in self._memory_by_hash[org_str]:
                if input_hash in self._memory_by_hash[org_str][claim_str]:
                    return self._memory_by_hash[org_str][claim_str][input_hash]

        saved = None
        if session:
            try:
                raw_input_data = request.model_dump(mode="json")
                claim_level_dicts = [c.model_dump(mode="json") for c in result.claim_level_codes]
                line_level_dicts = {
                    k: [c.model_dump(mode="json") for c in v]
                    for k, v in result.line_level_codes.items()
                }

                stmt = (
                    insert(CarcRarcAssessmentRecord)
                    .values(
                        assessment_id=result.assessment_id,
                        provider_organization_id=org_id,
                        claim_id=claim_id,
                        input_hash=input_hash,
                        claim_version=result.claim_version,
                        is_downcoded=result.is_downcoded,
                        overall_denial_category=result.overall_denial_category,
                        primary_disallowance_reason=result.primary_disallowance_reason,
                        carc_codes=request.carc_codes or [],
                        rarc_codes=request.rarc_codes or [],
                        claim_level_codes=claim_level_dicts,
                        line_level_codes=line_level_dicts,
                        clinical_rebuttal=result.clinical_rebuttal,
                        recommended_dispute_arguments=result.recommended_dispute_arguments,
                        rule_or_model_version=result.rule_or_model_version,
                        llm_enhanced=result.llm_enhanced,
                        confidence=result.confidence,
                        source_artifacts=result.source_artifacts,
                        raw_input=raw_input_data,
                    )
                    .on_conflict_do_nothing(constraint="uq_a04_assessment_tenant_claim_input")
                )
                session.execute(stmt)
                session.commit()

                # Retrieve persisted row (handles both fresh insert and duplicate replay)
                row = session.execute(
                    select(CarcRarcAssessmentRecord).where(
                        CarcRarcAssessmentRecord.provider_organization_id == org_id,
                        CarcRarcAssessmentRecord.claim_id == claim_id,
                        CarcRarcAssessmentRecord.input_hash == input_hash,
                    )
                ).scalar_one()

                saved = self._record_to_saved(row)
            except Exception as exc:
                session.rollback()
                logger.warning(f"Could not persist CARC/RARC assessment to PostgreSQL (falling back to memory): {exc}")

        if saved is None:
            saved = SavedCarcRarcAssessment(
                assessment_id=result.assessment_id,
                claim_id=claim_id,
                provider_organization_id=org_id,
                input_hash=input_hash,
                claim_version=result.claim_version,
                created_at=datetime.now(timezone.utc),
                result=result,
            )

        # Index in memory store
        self._memory_by_id.setdefault(org_str, {})[str(saved.assessment_id)] = saved
        self._memory_by_hash.setdefault(org_str, {}).setdefault(claim_str, {})[input_hash] = saved

        return saved

    def get_by_id(
        self,
        organization_id: UUID,
        assessment_id: UUID,
        db: Optional[Session] = None,
    ) -> Optional[SavedCarcRarcAssessment]:
        """Retrieve assessment by ID with strict tenant isolation."""
        session = db or self._db
        org_str = str(organization_id)
        ass_str = str(assessment_id)

        if session:
            try:
                row = session.execute(
                    select(CarcRarcAssessmentRecord).where(
                        CarcRarcAssessmentRecord.provider_organization_id == organization_id,
                        CarcRarcAssessmentRecord.assessment_id == assessment_id,
                    )
                ).scalar_one_or_none()
                if row:
                    return self._record_to_saved(row)
            except Exception as exc:
                session.rollback()
                logger.warning(f"PostgreSQL query failed, falling back to memory: {exc}")

        return self._memory_by_id.get(org_str, {}).get(ass_str)

    def get_latest_for_claim(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Session] = None,
    ) -> Optional[SavedCarcRarcAssessment]:
        """Retrieve latest assessment for a claim within tenant."""
        session = db or self._db
        if session:
            try:
                row = session.execute(
                    select(CarcRarcAssessmentRecord)
                    .where(
                        CarcRarcAssessmentRecord.provider_organization_id == organization_id,
                        CarcRarcAssessmentRecord.claim_id == claim_id,
                    )
                    .order_by(desc(CarcRarcAssessmentRecord.created_at))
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
    ) -> List[SavedCarcRarcAssessment]:
        """List historical assessments for a claim within tenant in reverse chronological order."""
        session = db or self._db
        if session:
            try:
                rows = session.execute(
                    select(CarcRarcAssessmentRecord)
                    .where(
                        CarcRarcAssessmentRecord.provider_organization_id == organization_id,
                        CarcRarcAssessmentRecord.claim_id == claim_id,
                    )
                    .order_by(desc(CarcRarcAssessmentRecord.created_at))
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

    def _record_to_saved(self, row: CarcRarcAssessmentRecord) -> SavedCarcRarcAssessment:
        from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
            A04CodeInterpretation,
        )

        claim_codes = [
            A04CodeInterpretation.model_validate(c) for c in (row.claim_level_codes or [])
        ]
        line_codes = {
            k: [A04CodeInterpretation.model_validate(c) for c in v]
            for k, v in (row.line_level_codes or {}).items()
        }

        def _parse_list(val: Any) -> List[str]:
            if isinstance(val, list):
                return [str(x) for x in val]
            if isinstance(val, str) and val.strip():
                try:
                    parsed = json.loads(val)
                    if isinstance(parsed, list):
                        return [str(x) for x in parsed]
                except Exception:
                    return [val]
            return []

        artifacts = row.source_artifacts if isinstance(row.source_artifacts, dict) else {}
        stored_status = artifacts.get("assessment_status")
        evidence_refs = _parse_list(artifacts.get("evidence_references"))
        available_ev = _parse_list(artifacts.get("available_evidence"))
        missing_ev = _parse_list(artifacts.get("missing_evidence"))
        limitations = _parse_list(artifacts.get("limitations"))

        has_codes = bool((row.carc_codes or []) or (row.rarc_codes or []))
        if stored_status in (
            "EVIDENCE_GROUNDED",
            "LIMITED_INTERPRETATION",
            "INSUFFICIENT_EVIDENCE",
            "NEEDS_REVIEW",
            "STALE_UNSUPPORTED",
        ):
            assessment_status = stored_status
            exec_status = (
                "INSUFFICIENT_EVIDENCE"
                if assessment_status == "INSUFFICIENT_EVIDENCE"
                else ("NEEDS_REVIEW" if assessment_status in ("NEEDS_REVIEW", "STALE_UNSUPPORTED") else "COMPLETED")
            )
        elif not has_codes:
            # Legacy assessment generated without CARC/RARC codes or evidence gating
            assessment_status = "STALE_UNSUPPORTED"
            exec_status = "NEEDS_REVIEW"
            limitations.append(
                "Historical assessment generated without persisted CARC/RARC codes or evidence gating; requires re-evaluation."
            )
        else:
            assessment_status = "EVIDENCE_GROUNDED"
            exec_status = "COMPLETED"

        output = A04Output(
            assessment_id=row.assessment_id,
            claim_id=row.claim_id,
            provider_organization_id=row.provider_organization_id,
            claim_version=row.claim_version,
            agent_id="A04_CARC_RARC_INTELLIGENCE",
            run_id=row.assessment_id,
            source_artifacts=artifacts,
            rule_or_model_version=row.rule_or_model_version,
            executed_at=row.created_at,
            execution_status=exec_status,
            assessment_status=assessment_status,
            evidence_references=evidence_refs,
            available_evidence=available_ev,
            missing_evidence=missing_ev,
            limitations=limitations,
            claim_level_codes=claim_codes,
            line_level_codes=line_codes,
            primary_disallowance_reason=row.primary_disallowance_reason,
            overall_denial_category=row.overall_denial_category,
            is_downcoded=row.is_downcoded,
            clinical_rebuttal=row.clinical_rebuttal,
            recommended_dispute_arguments=row.recommended_dispute_arguments or [],
            confidence=row.confidence,
            llm_enhanced=row.llm_enhanced,
        )

        return SavedCarcRarcAssessment(
            assessment_id=row.assessment_id,
            claim_id=row.claim_id,
            provider_organization_id=row.provider_organization_id,
            input_hash=row.input_hash,
            claim_version=row.claim_version,
            created_at=row.created_at,
            result=output,
        )


# Global singleton instance
a04_repository = CarcRarcAssessmentRepository()
