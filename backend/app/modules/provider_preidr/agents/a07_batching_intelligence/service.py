"""Domain service for Agent A07 — Batching Intelligence.

Orchestrates candidate pre-filtering, Ollama AI grouping, deterministic CMS compliance validation,
overlapping line item resolution, oversized group splitting, and assessment persistence.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.batching_rules import (
    count_qualified_line_items,
    evaluate_bundled_arrangement,
    evaluate_similar_condition_pathways,
    resolve_applicable_rule_version,
    validate_cooling_off,
    validate_line_item_limit,
    validate_open_negotiation,
    validate_payer_identity,
    validate_provider_identity,
    validate_service_date_window,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.ollama_grouper import (
    OllamaBatchGrouper,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchAssessmentResult,
    BatchCandidateClaim,
    BatchCandidateClaimLine,
    BatchGenerationRequest,
    BatchingEligibilityStatus,
    BatchingRuleVersion,
    HumanReviewStatus,
    IncompatibleClaim,
    ProposedBatch,
    ProposedGroupCandidate,
    SimilarityPathway,
    UnresolvedClaim,
    ValidationCheckResult,
)

logger = logging.getLogger(__name__)


class BatchingIntelligenceService:
    """Authoritative batch generation and regulatory validation service."""

    def __init__(self, ollama_grouper: Optional[OllamaBatchGrouper] = None) -> None:
        self.grouper = ollama_grouper or OllamaBatchGrouper()

    def generate_and_validate_batches(
        self, request: BatchGenerationRequest
    ) -> BatchAssessmentResult:
        """Execute the end-to-end 9-step batch generation and compliance workflow."""
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        assessment_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)
        trace: List[str] = []

        trace.append(f"Step 1: Received {len(request.claims)} candidate claims for tenant {request.tenant_id}.")

        # Step 2 & 3: Deterministic Pre-filters
        valid_claims: List[BatchCandidateClaim] = []
        incompatible_claims: List[IncompatibleClaim] = []
        unresolved_claims: List[UnresolvedClaim] = []
        claim_map: Dict[str, BatchCandidateClaim] = {}

        # Resolve governing rule version based on open negotiation dates
        on_dates = [c.open_negotiation_start_date for c in request.claims if c.open_negotiation_start_date]
        earliest_on_date = min(on_dates) if on_dates else None
        rule_version, rule_id = resolve_applicable_rule_version(earliest_on_date)
        trace.append(f"Governing Batching Rule: {rule_id} ({rule_version.value}).")

        for c in request.claims:

            # Check bundled payment arrangement
            if c.is_bundled_payment_arrangement:
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason="Claim represents a bundled payment arrangement requiring separate bundled dispute filing",
                        statutory_violation="45 CFR § 149.510(c)(3) (Bundled Exclusion)",
                    )
                )
                trace.append(f"Pre-filter excluded bundled claim {c.claim_id}.")
                continue

            # Check missing provider identity
            if not c.provider_npi and not c.provider_tin and not c.facility_id:
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason="Missing provider NPI, TIN, and facility identifier",
                        statutory_violation="45 CFR § 149.510(c)(3)(i)",
                    )
                )
                trace.append(f"Pre-filter excluded claim {c.claim_id} (missing provider identity).")
                continue

            # Check missing payer
            if not c.payer_id or not c.payer_id.strip():
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason="Missing payer identifier",
                        statutory_violation="45 CFR § 149.510(c)(3)(ii)",
                    )
                )
                trace.append(f"Pre-filter excluded claim {c.claim_id} (missing payer).")
                continue

            # Check active cooling-off
            if c.is_cooling_off_active:
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason=f"Claim is under active statutory cooling-off until {c.cooling_off_end_date}",
                        statutory_violation="45 CFR § 149.510(c)(4)(vi)",
                    )
                )
                trace.append(f"Pre-filter excluded claim {c.claim_id} (active cooling-off).")
                continue

            # Check A05 Federal IDR Eligibility (3 Distinct States: ELIGIBLE, INELIGIBLE, UNASSESSED)
            # 1. INELIGIBLE: Deterministic A05 assessment confirmed ineligibility
            if c.is_idr_eligible is False or c.eligibility_status == "INELIGIBLE":
                reason = c.ineligibility_reason or "Claim confirmed ineligible for Federal IDR by A05 assessment"
                citation = "45 CFR § 149.510 / CAA § 102"
                if c.statutory_regime and c.statutory_regime != "FEDERAL_NSA":
                    citation = f"Regime Mismatch: {c.statutory_regime} (Bifurcated under state law or non-NSA)"
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason=reason,
                        statutory_violation=citation,
                    )
                )
                trace.append(f"Pre-filter partitioned confirmed INELIGIBLE claim {c.claim_id}: {reason}.")
                continue

            # 2. UNASSESSED: Required eligibility assessment or evidence is unavailable
            # Never classify UNASSESSED as INELIGIBLE. Preserve in unresolved_claims. Never include in eligible batch.
            if (c.is_idr_eligible is None and c.eligibility_status != "ELIGIBLE") or c.eligibility_status == "UNASSESSED":
                reason = "Required Federal IDR eligibility assessment or evidence is unavailable (A05 assessment required before batching)"
                unresolved_claims.append(
                    UnresolvedClaim(
                        claim_id=c.claim_id,
                        status="UNASSESSED",
                        reason=reason,
                        required_action="Execute A05 Federal IDR Eligibility Assessment before batching",
                    )
                )
                trace.append(f"Pre-filter preserved UNASSESSED claim {c.claim_id} separately in unresolved claims.")
                continue

            # 3. ELIGIBLE: Positively established by A05 (proceeds to valid_claims)

            # Check empty claim lines
            if not c.lines:
                incompatible_claims.append(
                    IncompatibleClaim(
                        claim_id=c.claim_id,
                        reason="Claim contains zero qualified service line items",
                        statutory_violation="45 CFR § 149.510(c)(3)",
                    )
                )
                trace.append(f"Pre-filter excluded claim {c.claim_id} (no line items).")
                continue

            valid_claims.append(c)
            claim_map[c.claim_id] = c

        trace.append(f"Step 3 complete: {len(valid_claims)} valid claims retained for candidate grouping.")

        if not valid_claims:
            return BatchAssessmentResult(
                assessment_id=assessment_id,
                tenant_id=request.tenant_id,
                generation_run_id=run_id,
                created_at=created_at,
                governing_framework=rule_version,
                total_claims_evaluated=len(request.claims),
                total_lines_evaluated=sum(len(c.lines) for c in request.claims),
                proposed_batches=[],
                incompatible_claims=incompatible_claims,
                unresolved_claims=unresolved_claims,
                unassigned_line_items=[],
                llm_metadata={"used_ai": False, "note": "Zero claims passed deterministic pre-filters"},
                calculation_trace=trace,
            )

        # Step 4: Propose candidate groups (Ollama AI + Fallback)
        if request.use_llm_assist:
            rule_context_desc = (
                f"Applicable Framework: {rule_version.value}. "
                "For open negotiations on or after Nov 1, 2026, maximum 50 line items per batched dispute. "
                "Similar-condition pathways: (A) Single Patient Encounter, (B) Same or Comparable Service Code, (C) Specialty CPT Ranges."
            )
            proposal, llm_meta = self.grouper.propose_candidate_batches(
                valid_claims, rule_context_desc
            )
        else:
            proposal = self.grouper._deterministic_fallback_grouping(valid_claims)
            llm_meta = {"used_ai": False, "note": "Deterministic grouping requested via use_llm_assist=False"}
        trace.append(
            f"Step 4: AI grouper generated {len(proposal.proposed_groups)} candidate groups "
            f"(used_ai={llm_meta.get('used_ai')}, latency={llm_meta.get('latency_ms')}ms)."
        )

        # Step 5 & 6: Validate candidates & resolve overlaps
        globally_assigned_lines: Set[str] = set()
        validated_batches: List[ProposedBatch] = []
        batch_idx = 1

        for cand in proposal.proposed_groups:
            # Gather claims and lines belonging to this candidate
            cand_claims = [claim_map[cid] for cid in cand.claim_ids if cid in claim_map]
            if not cand_claims:
                continue

            # Check line deduplication against globally assigned lines
            valid_cand_lines: List[BatchCandidateClaimLine] = []
            cand_line_ids: List[str] = []
            for c in cand_claims:
                for line in c.lines:
                    if line.line_id in cand.line_ids and line.line_id not in globally_assigned_lines:
                        valid_cand_lines.append(line)
                        cand_line_ids.append(line.line_id)

            if not valid_cand_lines:
                continue
            selected_claim_ids = {line.claim_id for line in valid_cand_lines}
            cand_claims = [claim for claim in cand_claims if claim.claim_id in selected_claim_ids]

            # Step 7: Split oversized groups if needed
            if request.split_oversized and rule_version == BatchingRuleVersion.CMS_2026_UPDATED:
                splits = self._split_candidate_group(cand_claims, valid_cand_lines)
            else:
                splits = [(cand_claims, valid_cand_lines)]

            for split_claims, split_lines in splits:
                batch_obj = self._validate_single_batch(
                    group_index=batch_idx,
                    claims=split_claims,
                    lines=split_lines,
                    rule_version=rule_version,
                    rule_id=rule_id,
                    ai_explanation=cand.explanation,
                    as_of_date=request.as_of_date,
                )
                validated_batches.append(batch_obj)
                for lid in batch_obj.line_item_ids:
                    globally_assigned_lines.add(lid)
                batch_idx += 1

        # Collect unassigned items
        all_candidate_line_ids = {line.line_id for c in valid_claims for line in c.lines}
        unassigned_lines = sorted(list(all_candidate_line_ids - globally_assigned_lines))

        trace.append(
            f"Step 8: Final assessment produced {len(validated_batches)} proposed batches "
            f"({sum(1 for b in validated_batches if b.status == BatchingEligibilityStatus.ELIGIBLE)} fully eligible)."
        )

        return BatchAssessmentResult(
            assessment_id=assessment_id,
            tenant_id=request.tenant_id,
            generation_run_id=run_id,
            created_at=created_at,
            governing_framework=rule_version,
            total_claims_evaluated=len(request.claims),
            total_lines_evaluated=sum(len(c.lines) for c in request.claims),
            proposed_batches=validated_batches,
            incompatible_claims=incompatible_claims,
            unresolved_claims=unresolved_claims,
            unassigned_line_items=unassigned_lines,
            llm_metadata=llm_meta,
            calculation_trace=trace,
        )

    def _split_candidate_group(
        self,
        claims: List[BatchCandidateClaim],
        lines: List[BatchCandidateClaimLine],
    ) -> List[Tuple[List[BatchCandidateClaim], List[BatchCandidateClaimLine]]]:
        """Split groups exceeding the 50-item limit into valid batches preserving encounters."""
        q_count = count_qualified_line_items(lines)
        if q_count <= 50:
            return [(claims, lines)]

        # Under CMS 45 CFR § 149.510(c)(3)(iii)(A), items from a single patient encounter
        # cannot be artificially fragmented into multiple batched disputes.
        patient_ids = {c.patient_id for c in claims if c.patient_id}
        encounter_ids = {c.encounter_id for c in claims if c.encounter_id}
        if len(patient_ids) == 1 and len(encounter_ids) == 1:
            # Single encounter exceeding 50 items must not be split across disputes;
            # return as single group so _validate_single_batch records the 50-item limit violation
            return [(claims, lines)]

        # Group lines by claim to keep claims intact
        claim_lines_map: Dict[str, List[BatchCandidateClaimLine]] = {}
        for line in lines:
            claim_lines_map.setdefault(line.claim_id, []).append(line)

        claim_obj_map = {c.claim_id: c for c in claims}

        splits: List[Tuple[List[BatchCandidateClaim], List[BatchCandidateClaimLine]]] = []
        curr_claims: List[BatchCandidateClaim] = []
        curr_lines: List[BatchCandidateClaimLine] = []
        curr_count = 0

        for claim_id, c_lines in claim_lines_map.items():
            claim_q_count = count_qualified_line_items(c_lines)
            if curr_count + claim_q_count > 50 and curr_lines:
                # Flush current batch
                splits.append((curr_claims, curr_lines))
                curr_claims = [claim_obj_map[claim_id]]
                curr_lines = list(c_lines)
                curr_count = claim_q_count
            else:
                curr_claims.append(claim_obj_map[claim_id])
                curr_lines.extend(c_lines)
                curr_count += claim_q_count

        if curr_lines:
            splits.append((curr_claims, curr_lines))

        return splits

    def _validate_single_batch(
        self,
        group_index: int,
        claims: List[BatchCandidateClaim],
        lines: List[BatchCandidateClaimLine],
        rule_version: BatchingRuleVersion,
        rule_id: str,
        ai_explanation: Optional[str],
        as_of_date: Optional[date],
    ) -> ProposedBatch:
        """Run all independent deterministic CMS validation checks on a single proposed batch."""
        checks: List[ValidationCheckResult] = []
        failed: List[str] = []
        unresolved: List[str] = []

        # 1. Provider Identity
        chk_prov = validate_provider_identity(claims)
        checks.append(chk_prov)
        if not chk_prov.passed:
            if chk_prov.is_unresolved:
                unresolved.append(chk_prov.details)
            else:
                failed.append(chk_prov.details)

        # 2. Payer Identity
        chk_payer = validate_payer_identity(claims)
        checks.append(chk_payer)
        if not chk_payer.passed:
            if chk_payer.is_unresolved:
                unresolved.append(chk_payer.details)
            else:
                failed.append(chk_payer.details)

        # 3. Similar Condition Pathway
        pathway, specialty_fam, chk_sim = evaluate_similar_condition_pathways(claims)
        checks.append(chk_sim)
        if not chk_sim.passed:
            if chk_sim.is_unresolved:
                unresolved.append(chk_sim.details)
            else:
                failed.append(chk_sim.details)

        # 4. Service Date Window (30 business days)
        b_days, earliest_date, latest_date, chk_dates = validate_service_date_window(claims)
        checks.append(chk_dates)
        if not chk_dates.passed:
            if chk_dates.is_unresolved:
                unresolved.append(chk_dates.details)
            else:
                failed.append(chk_dates.details)

        # 5. Open Negotiation Timing
        chk_on = validate_open_negotiation(claims, as_of_date)
        checks.append(chk_on)
        if not chk_on.passed:
            if chk_on.is_unresolved:
                unresolved.append(chk_on.details)
            else:
                failed.append(chk_on.details)

        # 6. Cooling-Off Compliance
        chk_cool = validate_cooling_off(claims, rule_version)
        checks.append(chk_cool)
        if not chk_cool.passed:
            if chk_cool.is_unresolved:
                unresolved.append(chk_cool.details)
            else:
                failed.append(chk_cool.details)

        # 7. Line Item Limit
        q_count, chk_limit = validate_line_item_limit(lines, rule_version)
        checks.append(chk_limit)
        if not chk_limit.passed:
            failed.append(chk_limit.details)

        # Determine overall batch eligibility status
        if failed:
            status = BatchingEligibilityStatus.INELIGIBLE
        elif unresolved:
            status = BatchingEligibilityStatus.UNRESOLVED
        else:
            status = BatchingEligibilityStatus.ELIGIBLE

        on_starts = [c.open_negotiation_start_date for c in claims if c.open_negotiation_start_date]
        on_ends = [c.open_negotiation_end_date for c in claims if c.open_negotiation_end_date]

        return ProposedBatch(
            proposed_batch_id=f"batch-{uuid.uuid4().hex[:8]}",
            group_index=group_index,
            claim_ids=[c.claim_id for c in claims],
            line_item_ids=[line.line_id for line in lines],
            qualified_line_item_count=q_count,
            provider_npi=claims[0].provider_npi if claims else "",
            payer_id=claims[0].payer_id if claims else "",
            plan_id=claims[0].plan_id if claims else None,
            similarity_pathway=pathway,
            specialty_family=specialty_fam,
            earliest_service_date=earliest_date,
            latest_service_date=latest_date,
            service_date_interval_business_days=b_days,
            open_negotiation_start_date=min(on_starts) if on_starts else None,
            open_negotiation_end_date=max(on_ends) if on_ends else None,
            status=status,
            governing_rule_id=rule_id,
            rule_version=rule_version.value,
            validation_checks=checks,
            failed_criteria=failed,
            unresolved_criteria=unresolved,
            ai_explanation=ai_explanation,
            human_review_status=HumanReviewStatus.PENDING,
            reviewer_notes=None,
        )
