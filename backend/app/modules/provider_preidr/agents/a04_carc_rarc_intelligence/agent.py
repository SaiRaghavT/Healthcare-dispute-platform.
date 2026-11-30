"""Agent A04: CARC/RARC Intelligence Agent.

Interprets claim adjustment reason codes (CARCs) and remittance advice remark codes (RARCs),
detects improper downcoding or unbundling, and generates audit-ready clinical and statutory
rebuttals for No Surprises Act (NSA) Independent Dispute Resolution (IDR).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.assessment_repository import (
    CarcRarcAssessmentRepository,
    a04_repository,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.code_catalog import (
    CodeDefinition,
    detect_downcoding,
    lookup_carc,
    lookup_rarc,
    normalize_code,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.evidence_gating import (
    build_claim_evidence_bundle,
    evaluate_evidence_sufficiency,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.llm_rebuttal import (
    CarcRarcLLMRebuttalService,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04CodeInterpretation,
    A04Output,
    CarcRarcInterpretationRequest,
    DenialCategory,
    SavedCarcRarcAssessment,
)


class CarcRarcIntelligenceAgent:
    """Agent A04 orchestrator for remittance denial and adjustment code intelligence."""

    def __init__(
        self,
        rebuttal_service: Optional[CarcRarcLLMRebuttalService] = None,
        repository: Optional[CarcRarcAssessmentRepository] = None,
    ) -> None:
        self.rebuttal_service = rebuttal_service or CarcRarcLLMRebuttalService()
        self.repository = repository or a04_repository

    def interpret(
        self,
        request: CarcRarcInterpretationRequest,
        db: Optional[Any] = None,
        persist: bool = False,
    ) -> A04Output:
        """Interpret CARC and RARC codes with claim-scoped evidence retrieval and gating."""
        bundle = build_claim_evidence_bundle(
            request.claim_id,
            request.organization_id,
            request=request,
            db=db,
        )
        assessment_status, limitations = evaluate_evidence_sufficiency(bundle)
        effective_carcs = bundle.carc_codes
        effective_rarcs = bundle.rarc_codes
        effective_proc = bundle.procedure_codes[0] if bundle.procedure_codes else request.procedure_code
        effective_lines = bundle.line_items or request.line_items

        interpreted_codes: List[A04CodeInterpretation] = []
        carc_categories: List[str] = []

        # 1. Interpret CARC codes
        for code in effective_carcs:
            norm = normalize_code(code)
            defn = lookup_carc(norm)
            if defn:
                interpreted_codes.append(
                    A04CodeInterpretation(
                        code=norm,
                        code_type="CARC",
                        official_description=defn.official_description,
                        plain_language_meaning=defn.plain_language_meaning,
                        denial_category=defn.denial_category,
                        actionable_next_step=defn.actionable_next_step,
                        confidence=Decimal("1.00"),
                        is_downcoding=defn.is_downcoding,
                    )
                )
                carc_categories.append(defn.denial_category)
            else:
                interpreted_codes.append(
                    A04CodeInterpretation(
                        code=norm,
                        code_type="CARC",
                        official_description=f"Standard CARC adjustment code {norm}",
                        plain_language_meaning=f"Payer adjustment applied under code {norm}.",
                        denial_category=DenialCategory.OTHER.value,
                        actionable_next_step="Review complete 835 remittance advice record.",
                        confidence=Decimal("0.70"),
                        is_downcoding=False,
                    )
                )
                carc_categories.append(DenialCategory.OTHER.value)

        # 2. Interpret RARC codes
        for code in effective_rarcs:
            norm = normalize_code(code)
            defn = lookup_rarc(norm)
            if defn:
                interpreted_codes.append(
                    A04CodeInterpretation(
                        code=norm,
                        code_type="RARC",
                        official_description=defn.official_description,
                        plain_language_meaning=defn.plain_language_meaning,
                        denial_category=defn.denial_category,
                        actionable_next_step=defn.actionable_next_step,
                        confidence=Decimal("1.00"),
                        is_downcoding=defn.is_downcoding,
                    )
                )
                carc_categories.append(defn.denial_category)
            else:
                interpreted_codes.append(
                    A04CodeInterpretation(
                        code=norm,
                        code_type="RARC",
                        official_description=f"Standard RARC remark code {norm}",
                        plain_language_meaning=f"Payer remarking on adjustment under code {norm}.",
                        denial_category=DenialCategory.OTHER.value,
                        actionable_next_step="Inspect remittance advice context.",
                        confidence=Decimal("0.70"),
                        is_downcoding=False,
                    )
                )
                carc_categories.append(DenialCategory.OTHER.value)

        # 3. Detect downcoding patterns
        is_downcoded, downcode_reason = detect_downcoding(
            carc_codes=effective_carcs,
            rarc_codes=effective_rarcs,
        )

        # 4. Determine overall category
        if assessment_status == "INSUFFICIENT_EVIDENCE":
            overall_category = DenialCategory.OTHER.value
            primary_reason = "No CARC or RARC denial/adjustment codes are available for this claim."
        elif is_downcoded:
            overall_category = DenialCategory.IMPROPER_DOWNCODING.value
            primary_reason = downcode_reason
        elif DenialCategory.MEDICAL_NECESSITY.value in carc_categories:
            overall_category = DenialCategory.MEDICAL_NECESSITY.value
            primary_reason = "Payer denied reimbursement alleging lack of medical necessity."
        elif DenialCategory.UNBUNDLING.value in carc_categories:
            overall_category = DenialCategory.UNBUNDLING.value
            primary_reason = "Payer bundled or reduced procedure under multiple procedure/inclusive service rules."
        elif DenialCategory.MISSING_DOCUMENTATION.value in carc_categories:
            overall_category = DenialCategory.MISSING_DOCUMENTATION.value
            primary_reason = "Claim adjudication suspended or denied due to missing clinical documentation."
        elif DenialCategory.PRIOR_AUTH_MISSING.value in carc_categories:
            overall_category = DenialCategory.PRIOR_AUTH_MISSING.value
            primary_reason = "Payer denied reimbursement alleging lack of prior authorization or pre-certification."
        elif DenialCategory.BILLING_DISCREPANCY.value in carc_categories:
            overall_category = DenialCategory.BILLING_DISCREPANCY.value
            primary_reason = "Payer rejected or adjusted claim line due to invalid, unsupported, or mismatched billing code."
        elif DenialCategory.CONTRACTUAL_DISALLOWANCE.value in carc_categories:
            overall_category = DenialCategory.CONTRACTUAL_DISALLOWANCE.value
            primary_reason = "Charges reduced based on payer's maximum allowable fee schedule or QPA calculation."
        elif interpreted_codes:
            overall_category = interpreted_codes[0].denial_category
            primary_reason = interpreted_codes[0].plain_language_meaning
        else:
            overall_category = DenialCategory.OTHER.value
            primary_reason = "No specific adjustment reason codes provided."

        # 5. Generate evidence-gated rebuttal and dispute arguments
        rebuttal_text, dispute_args, conf, llm_enhanced = self.rebuttal_service.generate_rebuttal(
            carc_codes=effective_carcs,
            rarc_codes=effective_rarcs,
            denial_category=overall_category,
            procedure_code=effective_proc,
            billed_amount=bundle.billed_amount,
            allowed_amount=bundle.allowed_amount,
            paid_amount=bundle.paid_amount,
            clinical_summary=bundle.clinical_summary,
            is_downcoded=is_downcoded,
            sufficiency_status=assessment_status,
            available_evidence=bundle.available_evidence,
            missing_evidence=bundle.missing_evidence,
            limitations=limitations,
            evidence_references=bundle.evidence_references,
        )

        # Line-level mappings if line items provided
        line_level_codes: Dict[str, List[A04CodeInterpretation]] = {}
        if effective_lines:
            for idx, item in enumerate(effective_lines):
                item_carcs = item.get("carc_codes", [])
                item_rarcs = item.get("rarc_codes", [])
                item_codes = []
                for c in item_carcs:
                    cd = lookup_carc(c)
                    if cd:
                        item_codes.append(
                            A04CodeInterpretation(
                                code=cd.code,
                                code_type="CARC",
                                official_description=cd.official_description,
                                plain_language_meaning=cd.plain_language_meaning,
                                denial_category=cd.denial_category,
                                actionable_next_step=cd.actionable_next_step,
                                is_downcoding=cd.is_downcoding,
                            )
                        )
                for r in item_rarcs:
                    rd = lookup_rarc(r)
                    if rd:
                        item_codes.append(
                            A04CodeInterpretation(
                                code=rd.code,
                                code_type="RARC",
                                official_description=rd.official_description,
                                plain_language_meaning=rd.plain_language_meaning,
                                denial_category=rd.denial_category,
                                actionable_next_step=rd.actionable_next_step,
                                is_downcoding=rd.is_downcoding,
                            )
                        )
                if item_codes:
                    line_level_codes[str(idx + 1)] = item_codes

        exec_status = (
            "INSUFFICIENT_EVIDENCE"
            if assessment_status == "INSUFFICIENT_EVIDENCE"
            else ("NEEDS_REVIEW" if assessment_status == "NEEDS_REVIEW" else "COMPLETED")
        )
        source_artifacts = {
            "carc_count": str(len(effective_carcs)),
            "rarc_count": str(len(effective_rarcs)),
            "assessment_status": assessment_status,
            "evidence_references": json.dumps(bundle.evidence_references),
            "available_evidence": json.dumps(bundle.available_evidence),
            "missing_evidence": json.dumps(bundle.missing_evidence),
            "limitations": json.dumps(limitations),
        }

        ass_id = uuid4()
        out = A04Output(
            assessment_id=ass_id,
            claim_id=request.claim_id,
            provider_organization_id=request.organization_id,
            claim_version=1,
            agent_id="A04_CARC_RARC_INTELLIGENCE",
            run_id=ass_id,
            source_artifacts=source_artifacts,
            rule_or_model_version="CMS_X12_835_2026_V1",
            executed_at=datetime.now(timezone.utc),
            execution_status=exec_status,
            assessment_status=assessment_status,
            evidence_references=bundle.evidence_references,
            available_evidence=bundle.available_evidence,
            missing_evidence=bundle.missing_evidence,
            limitations=limitations,
            claim_level_codes=interpreted_codes,
            line_level_codes=line_level_codes,
            primary_disallowance_reason=primary_reason,
            overall_denial_category=overall_category,
            is_downcoded=is_downcoded,
            clinical_rebuttal=rebuttal_text,
            recommended_dispute_arguments=dispute_args,
            confidence=conf,
            llm_enhanced=llm_enhanced,
        )

        enriched_request = CarcRarcInterpretationRequest(
            claim_id=request.claim_id,
            organization_id=request.organization_id,
            carc_codes=effective_carcs,
            rarc_codes=effective_rarcs,
            billed_amount=bundle.billed_amount,
            paid_amount=bundle.paid_amount,
            allowed_amount=bundle.allowed_amount,
            procedure_code=effective_proc,
            clinical_summary=bundle.clinical_summary,
            line_items=effective_lines,
        )
        if persist:
            self.repository.save_assessment(enriched_request, out, db=db)

        return out

    def get_assessment(
        self,
        organization_id: UUID,
        assessment_id: UUID,
        db: Optional[Any] = None,
    ) -> Optional[SavedCarcRarcAssessment]:
        """Retrieve a specific CARC/RARC assessment by ID with tenant isolation."""
        return self.repository.get_by_id(organization_id, assessment_id, db=db)

    def get_latest_claim_assessment(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Any] = None,
    ) -> Optional[SavedCarcRarcAssessment]:
        """Retrieve latest assessment for a claim with tenant isolation."""
        return self.repository.get_latest_for_claim(organization_id, claim_id, db=db)

    def list_claim_assessments(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Any] = None,
        limit: int = 20,
    ) -> List[SavedCarcRarcAssessment]:
        """List historical assessments for a claim with tenant isolation."""
        return self.repository.list_for_claim(organization_id, claim_id, db=db, limit=limit)
