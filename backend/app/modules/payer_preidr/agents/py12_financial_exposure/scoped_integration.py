"""Opt-in canonical and typed upstream integration for PY-12; no DB writes or rule defaults."""
from __future__ import annotations

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .canonical_adapter import prepare_canonical_financials, read_canonical_financial_records
from .graph import _fallback
from .integration_schemas import (
    IntegrationFinding,
    NegotiationAndIDRSummary,
    QPAComparisonSummary,
    ScopedFinancialResult,
    ScopedFinancialSummary,
    TrustedFinancialContext,
    UpstreamAdvisorySummary,
)
from .schemas import AssessmentStatus, FinancialAssessmentRequest, FinancialAssessmentResponse, PY12Config, revalidate
from .service import assess_financial_exposure
from .upstream_adapter import clone_upstream, evaluate_financial_upstream


def _blocked_response(payload, findings: list[IntegrationFinding]) -> FinancialAssessmentResponse:
    codes = [f"{f.source}:{f.code}" for f in findings]
    response = FinancialAssessmentResponse.model_validate(
        _fallback({"payload": payload}, codes or ["canonical_scope_unknown"])
    )
    has_conflict = any(f.status == "CONFLICT" for f in findings)
    conflict_codes = [f"{f.source}:{f.code}" for f in findings if f.status == "CONFLICT"]
    review_reasons = list(dict.fromkeys([*response.human_review_reasons, *codes]))
    return response.model_copy(
        update={
            "status": AssessmentStatus.CONFLICT if has_conflict else AssessmentStatus.UNKNOWN,
            "conflict_codes": conflict_codes,
            "human_review_required": True,
            "human_review_reasons": review_reasons,
            "source_references": list(dict.fromkeys(ref for f in findings for ref in f.references)),
        }
    )


def run_scoped_py12(
    payload: FinancialAssessmentRequest | dict,
    *,
    context: TrustedFinancialContext | dict,
    records=None,
    session=None,
    py05=(),
    py07=(),
    py08=(),
    py11=(),
    config: PY12Config | dict | None = None,
    evidence_verifier=None,
) -> ScopedFinancialResult:
    """Execute PY-12 with trusted canonical data and pinned upstream outputs.

    The caller owns authentication/authorization of the read-only canonical session
    and upstream pin provenance. Legacy `run_py12` and `orchestrator.py` remain unchanged.
    """
    findings: list[IntegrationFinding] = []
    canonical_bundle: dict = {}
    upstream_bundle: dict = {}
    summary: ScopedFinancialSummary | None = None

    try:
        request = revalidate(FinancialAssessmentRequest, payload)
        settings = revalidate(PY12Config, config) if config is not None else PY12Config()
        trusted_ctx = clone_upstream(TrustedFinancialContext, context)
        if trusted_ctx.evaluation_at != request.assessment_timestamp:
            raise ValueError("trusted_evaluation_clock_mismatch")
        if (records is None) == (session is None):
            raise ValueError("one_canonical_source_required")
        if session is not None:
            records = read_canonical_financial_records(session, trusted_ctx.scope)

        prepared, canonical_data, canonical_findings, canonical_records = prepare_canonical_financials(
            request, trusted_ctx.scope, records
        )
        findings.extend(canonical_findings)
        claim_summaries, line_summaries, neg_idr_summary, canonical_sources = canonical_data or (
            [],
            {},
            NegotiationAndIDRSummary(currency=request.financials.currency),
            (),
        )
        canonical_bundle = {
            "scope": trusted_ctx.scope,
            "input": request,
            "prepared": prepared,
            "config": settings,
            "records_digest": snapshot_digest(canonical_records),
        }

        if prepared is not None:
            evaluation, advisory, qpa_comparison, batch_exposures, upstream_findings = evaluate_financial_upstream(
                prepared,
                settings,
                trusted_ctx,
                canonical_records,
                line_summaries,
                py05=py05,
                py07=py07,
                py08=py08,
                py11=py11,
                evidence_verifier=evidence_verifier,
            )
            findings.extend(upstream_findings)
            upstream_bundle = {"evaluation": evaluation}

            has_conflict = any(f.status == "CONFLICT" for f in findings)
            if has_conflict:
                response = _blocked_response(prepared, findings)
                reconciliation_status = "CONFLICT"
            else:
                response = assess_financial_exposure(prepared, settings)
                unknown_findings = [f for f in upstream_findings if f.status == "UNKNOWN"]
                review_findings = [f for f in upstream_findings if f.status in {"REVIEW", "FAIL"}]
                extra_reasons = [f"{f.source}:{f.code}" for f in unknown_findings + review_findings]
                extra_missing = [f"{f.source}:{f.code}" for f in unknown_findings]
                extra_refs = [ref for f in upstream_findings for ref in f.references]
                merged_reasons = list(dict.fromkeys([*response.human_review_reasons, *extra_reasons]))
                merged_missing = list(dict.fromkeys([*response.missing_information, *extra_missing]))
                merged_refs = list(dict.fromkeys([*response.source_references, *canonical_sources, *extra_refs]))
                merged_warnings = list(response.warnings)
                if unknown_findings:
                    merged_warnings.append("One or more upstream advisory contexts are missing, stale, or unverified.")
                if response.status == AssessmentStatus.CONFLICT:
                    eff_status = AssessmentStatus.CONFLICT
                elif unknown_findings or response.status == AssessmentStatus.UNKNOWN:
                    eff_status = AssessmentStatus.UNKNOWN
                elif merged_reasons or response.status == AssessmentStatus.NEEDS_REVIEW:
                    eff_status = AssessmentStatus.NEEDS_REVIEW
                else:
                    eff_status = response.status
                response = response.model_copy(
                    update={
                        "status": eff_status,
                        "human_review_required": True,
                        "human_review_reasons": merged_reasons,
                        "missing_information": merged_missing,
                        "source_references": merged_refs,
                        "warnings": merged_warnings,
                    }
                )
                reconciliation_status = "UNKNOWN" if (unknown_findings or response.status == AssessmentStatus.UNKNOWN) else "READY"

            summary = ScopedFinancialSummary(
                reconciliation_status=reconciliation_status,
                currency=request.financials.currency,
                claims=tuple(claim_summaries),
                qpa_comparison=qpa_comparison,
                batch_exposures=batch_exposures,
                negotiation_and_idr=neg_idr_summary,
                upstream_advisory=advisory,
                source_references=tuple(dict.fromkeys([*canonical_sources, *response.source_references])),
            )
        else:
            response = _blocked_response(request, findings)
            reconciliation_status = "CONFLICT" if any(f.status == "CONFLICT" for f in findings) else "UNKNOWN"
            summary = ScopedFinancialSummary(
                reconciliation_status=reconciliation_status,
                currency=request.financials.currency,
                claims=tuple(claim_summaries),
                qpa_comparison=QPAComparisonSummary(status="UNAVAILABLE", currency=request.financials.currency),
                batch_exposures=(),
                negotiation_and_idr=neg_idr_summary,
                upstream_advisory=UpstreamAdvisorySummary(),
                source_references=canonical_sources,
            )
    except Exception as exc:
        code = (
            str(exc)
            if type(exc) is ValueError
            and str(exc)
            in {
                "trusted_evaluation_clock_mismatch",
                "one_canonical_source_required",
                "canonical_reader_has_pending_writes",
            }
            else "scoped_integration_unavailable"
        )
        findings.append(IntegrationFinding(source="integration", component="integrity", status="UNKNOWN", code=code))
        response = _blocked_response(payload, findings)
        summary = ScopedFinancialSummary(
            reconciliation_status="UNKNOWN",
            currency=None,
            qpa_comparison=QPAComparisonSummary(status="UNAVAILABLE"),
            negotiation_and_idr=NegotiationAndIDRSummary(),
            upstream_advisory=UpstreamAdvisorySummary(),
        )

    statuses = {f.status for f in findings}
    overall_status = "CONFLICT" if "CONFLICT" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "READY"
    values = {
        "assessment": response,
        "canonical": canonical_bundle,
        "upstream": upstream_bundle,
        "summary": summary,
    }
    return ScopedFinancialResult(
        status=overall_status,
        findings=tuple(findings),
        **{f"{name}_snapshot": snapshot_json(val) for name, val in values.items()},
        **{f"{name}_digest": snapshot_digest(val) for name, val in values.items()},
    )
