"""Agent A05: Federal IDR Eligibility Engine.

Evaluates claim dispute eligibility under the No Surprises Act (45 CFR § 149),
determining statutory jurisdiction (Federal NSA vs. State Specified Process vs. Excluded),
qualifying service scope, network and plan conditions, and mandatory administrative fees.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.eligibility_repository import (
    IdrEligibilityRepository,
    a05_repository,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    NetworkStatus,
    SavedIdrEligibilityDetermination,
    ServiceType,
    StatutoryRegime,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.statutory_rules import (
    ANCILLARY_SPECIALTIES_NO_WAIVER,
    APPROVED_SPECIFIED_STATE_PROCESSES,
    CERTIFIED_ENTITY_SINGLE_FEE_RANGE,
    FEDERAL_ADMIN_FEE_AMOUNT,
    HOSPITAL_OR_ASC_FACILITY_POS,
    POS_AIR_AMBULANCE,
    POS_EMERGENCY_ROOM,
    POS_GROUND_AMBULANCE,
    STATUTORY_RULE_VERSION,
    calculate_federal_admin_fee,
)


class FederalIdrEligibilityAgent:
    """Agent A05 orchestrator for statutory dispute eligibility auditing."""

    def __init__(
        self,
        repository: Optional[IdrEligibilityRepository] = None,
    ) -> None:
        self.repository = repository or a05_repository

    def evaluate(
        self,
        request: A05EligibilityRequest,
        db: Optional[Any] = None,
        persist: bool = False,
    ) -> A05Output:
        """
        Evaluate claim statutory eligibility against 45 CFR § 149 criteria.
        
        Evaluates 4 regulatory pillars:
        1. Coverage Type Exclusion (Commercial/FEHB vs. Medicare/Medicaid/VA).
        2. Network Contract Status (Out-of-Network required).
        3. Service Scope (Emergency, Non-Emergency in-facility, Air Ambulance).
        4. Statutory Jurisdiction (Federal NSA vs. Specified State Law).
        """
        rationale: List[str] = []
        exclusions: List[str] = []
        missing_evidence: List[str] = []
        is_eligible = True
        state_process_name: Optional[str] = None

        # Fail-closed check: Validate presence of mandatory statutory facts
        missing_mandatory = []
        if not request.coverage_type or str(request.coverage_type).strip().upper() in ("", "NONE", "UNKNOWN"):
            missing_mandatory.append("coverage_type")
        if not request.network_status or str(request.network_status).strip().upper() in ("", "NONE", "UNKNOWN"):
            missing_mandatory.append("network_status")
        if not request.place_of_service or str(request.place_of_service).strip().upper() in ("", "NONE", "UNKNOWN"):
            missing_mandatory.append("place_of_service")

        if missing_mandatory:
            err_msg = (
                f"Statutory Evaluation Halted: Missing mandatory eligibility facts ({', '.join(missing_mandatory)}). "
                f"Cannot evaluate IDR eligibility without explicit coverage, network status, and place of service."
            )
            exclusions.append(err_msg)
            missing_evidence.extend(missing_mandatory)
            det_id = uuid4()
            halted_out = A05Output(
                determination_id=det_id,
                claim_id=request.claim_id,
                provider_organization_id=request.organization_id,
                claim_version=1,
                agent_id="A05_FEDERAL_IDR_ELIGIBILITY",
                run_id=det_id,
                is_eligible=False,
                status="INSUFFICIENT_DATA",
                statutory_regime=StatutoryRegime.INELIGIBLE_EXCLUDED,
                service_type=ServiceType.OTHER,
                coverage_type=CoverageType.OTHER,
                federal_admin_fee=Decimal("0.00"),
                estimated_entity_fee_range={},
                eligibility_rationale=[],
                exclusion_reasons=exclusions,
                missing_evidence_required=missing_evidence,
                state_specified_process_name=None,
                evaluated_facts={"place_of_service": request.place_of_service},
                unresolved_facts=missing_mandatory,
                confidence=Decimal("1.00"),
                rule_version=STATUTORY_RULE_VERSION,
                executed_at=datetime.now(timezone.utc),
                execution_status="FAILED",
            )
            if persist or db is not None:
                self.repository.save_determination(request, halted_out, db=db)
            return halted_out

        # Normalize coverage type
        cov_str = str(request.coverage_type).upper()
        if "SELF" in cov_str:
            coverage_enum = CoverageType.COMMERCIAL_SELF_INSURED
        elif "FULLY" in cov_str or "COMMERCIAL" in cov_str:
            coverage_enum = CoverageType.COMMERCIAL_FULLY_INSURED
        elif "FEHB" in cov_str or "FEDERAL_EMPLOYEE" in cov_str:
            coverage_enum = CoverageType.FEDERAL_EMPLOYEE
        elif "MEDICARE" in cov_str:
            coverage_enum = CoverageType.MEDICARE
        elif "MEDICAID" in cov_str:
            coverage_enum = CoverageType.MEDICAID
        elif "TRICARE" in cov_str or "VA" in cov_str:
            coverage_enum = CoverageType.TRICARE_VA
        elif "WORKER" in cov_str:
            coverage_enum = CoverageType.WORKERS_COMP
        elif "UNINSURED" in cov_str or "SELF_PAY" in cov_str:
            coverage_enum = CoverageType.UNINSURED
        else:
            coverage_enum = CoverageType.OTHER

        # Normalize network status
        net_str = str(request.network_status).upper()
        is_oon = "OUT" in net_str
        network_enum = NetworkStatus.OUT_OF_NETWORK if is_oon else NetworkStatus.IN_NETWORK

        # ---------------------------------------------------------------------
        # Pillar 1: Coverage Type Verification
        # ---------------------------------------------------------------------
        if coverage_enum in (CoverageType.MEDICARE, CoverageType.MEDICAID):
            is_eligible = False
            exclusions.append(
                f"Statutory Exclusion: {coverage_enum.value} claims are governed by Title XVIII / Title XIX "
                f"statutory fee schedules and are explicitly excluded from No Surprises Act IDR (45 CFR § 149)."
            )
        elif coverage_enum in (CoverageType.TRICARE_VA, CoverageType.WORKERS_COMP):
            is_eligible = False
            exclusions.append(
                f"Statutory Exclusion: {coverage_enum.value} claims are subject to military/state-specific "
                f"statutory compensation schedules outside the scope of the No Surprises Act."
            )
        elif coverage_enum == CoverageType.UNINSURED:
            is_eligible = False
            exclusions.append(
                "Statutory Exclusion: Uninsured / self-pay patient claims are governed by the Patient-Provider "
                "Dispute Resolution (PPDR) Good Faith Estimate process under 45 CFR § 149.620, not Federal IDR."
            )
        else:
            rationale.append(
                f"Coverage Condition Met: {coverage_enum.value} is an eligible health plan category "
                f"under 45 CFR § 149.30."
            )

        # ---------------------------------------------------------------------
        # Pillar 2: Network Contract Status
        # ---------------------------------------------------------------------
        if not is_oon:
            is_eligible = False
            exclusions.append(
                "Contract Condition Failed: Provider had an active participating in-network contract "
                "with the payer on the date of service. Contractual rate disputes must follow private "
                "in-network arbitration or agreement terms, not Federal IDR."
            )
        else:
            rationale.append(
                "Network Condition Met: Provider was out-of-network with no participating contract on the date of service."
            )

        # ---------------------------------------------------------------------
        # Pillar 3: Statutory Service Scope & Place of Service (45 CFR § 149.30)
        # ---------------------------------------------------------------------
        pos = str(request.place_of_service).strip()
        spec_clean = (request.provider_specialty or "").strip().upper()

        if pos == POS_EMERGENCY_ROOM or str(request.service_category).upper() == "EMERGENCY":
            service_enum = ServiceType.EMERGENCY
            rationale.append(
                "Service Scope Met: Emergency department services (Place of Service 23) qualify for mandatory "
                "statutory protection under 45 CFR § 149.110."
            )
            if request.notice_and_consent_given:
                rationale.append(
                    "Notice & Consent Ineffective: Patient signature does not waive NSA protections because "
                    "Notice and Consent is statutorily prohibited for emergency services (45 CFR § 149.410)."
                )

        elif pos == POS_AIR_AMBULANCE or str(request.service_category).upper() == "AIR_AMBULANCE":
            service_enum = ServiceType.AIR_AMBULANCE
            rationale.append(
                "Service Scope Met: Out-of-network air ambulance transportation qualifies under 45 CFR § 149.130."
            )

        elif pos == POS_GROUND_AMBULANCE:
            service_enum = ServiceType.OTHER
            is_eligible = False
            exclusions.append(
                "Service Scope Excluded: Ground ambulance transportation (Place of Service 41) is currently "
                "excluded from the Federal No Surprises Act dispute resolution process."
            )

        elif pos in HOSPITAL_OR_ASC_FACILITY_POS:
            service_enum = ServiceType.NON_EMERGENCY_IN_FACILITY
            fac_net = (request.facility_network_status or "UNKNOWN").strip().upper()

            if fac_net == "IN_NETWORK":
                rationale.append(
                    f"Service Scope Met: Non-emergency service rendered at a participating in-network facility "
                    f"(Place of Service {pos}) by an out-of-network provider under 45 CFR § 149.120."
                )
                # Check Notice and Consent waiver
                if request.notice_and_consent_given:
                    if spec_clean in ANCILLARY_SPECIALTIES_NO_WAIVER:
                        rationale.append(
                            f"Notice & Consent Ineffective: Provider specialty '{spec_clean}' is a statutory "
                            f"ancillary specialty (45 CFR § 149.420(b)) for which balance billing waivers are legally void."
                        )
                    else:
                        is_eligible = False
                        exclusions.append(
                            "Notice & Consent Waiver Active: Patient validly executed an NSA Notice and Consent "
                            "waiver for non-ancillary elective care, forfeiting surprise billing balance protections."
                        )
            elif fac_net == "OUT_OF_NETWORK":
                service_enum = ServiceType.OTHER
                is_eligible = False
                exclusions.append(
                    f"Service Scope Excluded: Elective non-emergency service rendered at an out-of-network "
                    f"facility (POS {pos}) is not subject to No Surprises Act balance billing protections."
                )
            else:
                missing_evidence.append(
                    "Host facility in-network status is UNKNOWN. Verification of host facility network "
                    "participation agreement is required to certify non-emergency eligibility."
                )
        else:
            service_enum = ServiceType.OTHER
            is_eligible = False
            exclusions.append(
                f"Service Scope Excluded: Place of Service '{pos}' is not an eligible statutory facility "
                f"or emergency setting under 45 CFR § 149."
            )

        # ---------------------------------------------------------------------
        # Pillar 4: Statutory Jurisdiction (Federal vs. State Specified Process)
        # ---------------------------------------------------------------------
        state_code = (request.state_of_service or "").strip().upper()

        if not is_eligible:
            regime = StatutoryRegime.INELIGIBLE_EXCLUDED
        elif coverage_enum in (CoverageType.COMMERCIAL_SELF_INSURED, CoverageType.FEDERAL_EMPLOYEE):
            regime = StatutoryRegime.FEDERAL_NSA
            rationale.append(
                f"Jurisdiction: Commercial self-insured (ERISA) / FEHB plans are subject to exclusive "
                f"Federal NSA jurisdiction under 45 CFR § 149.510 (State law is preempted by ERISA § 514)."
            )
        elif coverage_enum == CoverageType.COMMERCIAL_FULLY_INSURED and state_code in APPROVED_SPECIFIED_STATE_PROCESSES:
            regime = StatutoryRegime.STATE_SPECIFIED_PROCESS
            state_process_name = APPROVED_SPECIFIED_STATE_PROCESSES[state_code]
            rationale.append(
                f"Jurisdiction: Fully insured commercial claim in {state_code} is governed by CMS-approved "
                f"Specified State Law process: {state_process_name} (45 CFR § 149.510(a))."
            )
        else:
            regime = StatutoryRegime.FEDERAL_NSA
            rationale.append(
                "Jurisdiction: Claim is subject to Federal No Surprises Act Independent Dispute Resolution (CMS)."
            )

        # ---------------------------------------------------------------------
        # Fee Structure (CMS statutory fee schedule with effective date gating)
        # ---------------------------------------------------------------------
        dispute_dt: Optional[date] = None
        if request.dispute_filing_date:
            dispute_dt = request.dispute_filing_date
        elif request.date_of_service:
            try:
                dispute_dt = date.fromisoformat(str(request.date_of_service)[:10])
            except (ValueError, TypeError):
                dispute_dt = None

        admin_fee = calculate_federal_admin_fee(dispute_dt)
        if is_eligible:
            rationale.append(
                f"Statutory Administrative Fee: ${admin_fee} per party per 45 CFR § 149.510(d)(2) "
                f"(fee schedule for dispute date: {dispute_dt or 'effective June 11, 2026 onwards'})."
            )

        entity_fees = {
            "single_low": str(CERTIFIED_ENTITY_SINGLE_FEE_RANGE["low"]),
            "single_high": str(CERTIFIED_ENTITY_SINGLE_FEE_RANGE["high"]),
        }

        evaluated_facts = {
            "coverage_type": coverage_enum.value,
            "network_status": network_enum.value,
            "place_of_service": request.place_of_service,
            "facility_network_status": request.facility_network_status,
            "provider_specialty": request.provider_specialty,
            "state_of_service": request.state_of_service,
            "notice_and_consent_given": request.notice_and_consent_given,
            "procedure_codes": request.procedure_codes or [],
            "date_of_service": request.date_of_service,
        }

        outcome_status = "ELIGIBLE" if is_eligible else ("INELIGIBLE" if regime == StatutoryRegime.INELIGIBLE_EXCLUDED else "UNRESOLVED")
        det_id = uuid4()

        out = A05Output(
            determination_id=det_id,
            claim_id=request.claim_id,
            provider_organization_id=request.organization_id,
            claim_version=1,
            agent_id="A05_FEDERAL_IDR_ELIGIBILITY",
            run_id=det_id,
            is_eligible=is_eligible,
            status=outcome_status,
            statutory_regime=regime,
            service_type=service_enum,
            coverage_type=coverage_enum,
            federal_admin_fee=admin_fee,
            estimated_entity_fee_range=entity_fees,
            eligibility_rationale=rationale,
            exclusion_reasons=exclusions,
            missing_evidence_required=missing_evidence,
            state_specified_process_name=state_process_name,
            evaluated_facts=evaluated_facts,
            unresolved_facts=missing_evidence,
            confidence=Decimal("1.00"),
            rule_version=STATUTORY_RULE_VERSION,
            executed_at=datetime.now(timezone.utc),
            execution_status="COMPLETED",
        )

        if persist or db is not None:
            self.repository.save_determination(request, out, db=db)

        return out

    def get_determination(
        self,
        organization_id: UUID,
        determination_id: UUID,
        db: Optional[Any] = None,
    ) -> Optional[SavedIdrEligibilityDetermination]:
        """Retrieve a specific Federal IDR eligibility determination by ID with tenant isolation."""
        return self.repository.get_by_id(organization_id, determination_id, db=db)

    def get_latest_claim_determination(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Any] = None,
    ) -> Optional[SavedIdrEligibilityDetermination]:
        """Retrieve latest determination for a claim with tenant isolation."""
        return self.repository.get_latest_for_claim(organization_id, claim_id, db=db)

    def list_claim_determinations(
        self,
        organization_id: UUID,
        claim_id: UUID,
        db: Optional[Any] = None,
        limit: int = 20,
    ) -> List[SavedIdrEligibilityDetermination]:
        """List historical determinations for a claim with tenant isolation."""
        return self.repository.list_for_claim(organization_id, claim_id, db=db, limit=limit)
