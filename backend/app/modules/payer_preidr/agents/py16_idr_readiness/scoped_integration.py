"""Opt-in trusted readiness execution; caller metadata grants no exemptions or authority."""
from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from ..py13_dispute_triage.integration_schemas import IntegrationFinding
from ..py13_dispute_triage.upstream_adapter import clone
from .canonical_adapter import read_canonical_records, validate_canonical
from .graph import _fallback
from .integration_schemas import (
    CanonicalReadinessRecords,
    ReadinessApplicabilityInputs,
    ScopedReadinessResult,
    TrustedReadinessContext,
)
from .schemas import PY16Config, PY16Request, PY16Response
from .service import assess_readiness
from .upstream_adapter import (
    FIELDS,
    check_document_visibility,
    verify_base_upstreams,
    verify_py13,
    verify_py15,
    verify_py15_history,
)


def _revalidate_request_and_config(payload, config):
    raw_payload = payload.model_dump(mode="python", warnings=False) if isinstance(payload, PY16Request) else payload
    request = PY16Request.model_validate(raw_payload)
    request = PY16Request.model_validate(request.model_dump(mode="python"))
    if config is None:
        settings = PY16Config()
    else:
        raw_cfg = config.model_dump(mode="python", warnings=False) if isinstance(config, PY16Config) else config
        settings = PY16Config.model_validate(raw_cfg)
        settings = PY16Config.model_validate(settings.model_dump(mode="python"))
    return request, settings


def run_scoped_py16(
    payload,
    *,
    context,
    records=None,
    session=None,
    py05=None,
    py07=None,
    py08=None,
    py11=None,
    py12=None,
    py13=None,
    py15=None,
    py15_history=None,
    applicability_inputs=None,
    config=None,
    provider_verifier=None,
    evidence_verifier=None,
    _governed_exemptions=None,
) -> ScopedReadinessResult:
    """Assess IDR readiness over verified canonical ownership, 7 upstream assessments, and protected PY-15 history."""
    findings: list[IntegrationFinding] = []
    canonical, upstream, app_snapshot_data = {}, {}, {}
    request, tier, outcome_summary, response = None, None, None, None

    def add_finding(finding: IntegrationFinding):
        if finding not in findings:
            findings.append(finding)

    try:
        request, settings = _revalidate_request_and_config(payload, config)
        trusted = clone(TrustedReadinessContext, context)
        app_inputs = (
            ReadinessApplicabilityInputs()
            if applicability_inputs is None
            else clone(ReadinessApplicabilityInputs, applicability_inputs)
        )
        if trusted.evaluation_at != request.assessment_timestamp:
            raise ValueError("trusted_evaluation_clock_mismatch")
        if (records is None) == (session is None):
            raise ValueError("one_canonical_source_required")
        if provider_verifier is None or evidence_verifier is None:
            raise ValueError("independent_verifiers_required")
        if isinstance(request.case_metadata, dict) and request.case_metadata.get("dimension_applicability"):
            add_finding(IntegrationFinding(source="applicability", status="CONFLICT", code="caller_exemption_untrusted"))
            raise ValueError("caller_exemption_untrusted")

        rows = (
            read_canonical_records(session, trusted.scope)
            if session is not None
            else clone(CanonicalReadinessRecords, records)
        )
        canonical_problems, selected_lines, _ = validate_canonical(request, trusted.scope, rows)
        for item in canonical_problems:
            add_finding(item)
        if canonical_problems:
            raise ValueError("canonical_ownership_unavailable")
        digest = snapshot_digest(rows)
        base_supplied = {
            "PY-05": py05,
            "PY-07": py07,
            "PY-08": py08,
            "PY-11": py11,
            "PY-12": py12,
        }

        def verify():
            if (
                provider_verifier(
                    trusted.subject_reference,
                    "canonical",
                    trusted.canonical_provider_reference,
                    trusted.scope,
                    str(trusted.scope.dispute_id),
                    digest,
                    digest,
                    trusted.evaluation_at,
                )
                is not True
            ):
                add_finding(IntegrationFinding(source="canonical", status="UNKNOWN", code="canonical_provider_not_authorized"))
                raise ValueError("canonical_provider_not_authorized")

            accepted, retained, base_problems, _ = verify_base_upstreams(
                trusted, rows, selected_lines, base_supplied, provider_verifier, evidence_verifier
            )
            for item in base_problems:
                add_finding(item)
            if len(accepted) != 5 or any(item.status in {"UNKNOWN", "CONFLICT"} for item in base_problems):
                raise ValueError("trusted_base_upstream_unavailable")

            py13_env, py13_problems = verify_py13(
                trusted, rows, py13, provider_verifier, evidence_verifier, retained
            )
            for item in py13_problems:
                add_finding(item)
            if py13_env is None or any(item.status in {"UNKNOWN", "CONFLICT"} for item in py13_problems):
                raise ValueError("trusted_py13_unavailable")
            accepted["PY-13"] = py13_env.assessment.assessment
            retained["PY-13"] = py13_env

            py15_env, py15_problems = verify_py15(
                trusted, rows, py15, provider_verifier, evidence_verifier, retained
            )
            for item in py15_problems:
                add_finding(item)
            if py15_env is None or any(item.status in {"UNKNOWN", "CONFLICT"} for item in py15_problems):
                raise ValueError("trusted_py15_unavailable")
            accepted["PY-15"] = py15_env.assessment.assessment
            retained["PY-15"] = py15_env

            hist_env, verified_outcome, hist_problems = verify_py15_history(
                trusted, rows, py15_history, py15_env, provider_verifier, evidence_verifier
            )
            negotiation_exempt = bool(
                _governed_exemptions and any(getattr(d, "value", str(d)) == "negotiation" for d in _governed_exemptions)
            )
            for item in hist_problems:
                if negotiation_exempt and item.code == "py15_outcome_missing":
                    continue
                add_finding(item)
            blocking_hist = [
                item for item in hist_problems
                if item.status in {"UNKNOWN", "CONFLICT"}
                and not (negotiation_exempt and item.code == "py15_outcome_missing")
            ]
            if hist_env is None or verified_outcome is None or blocking_hist:
                raise ValueError("trusted_py15_history_unavailable")
            retained["PY-15-HISTORY"] = hist_env

            # Request evidence visibility & authorization checks.
            req_refs = frozenset(item.reference for item in request.evidence if item.reference)
            if req_refs:
                if (
                    not req_refs <= trusted.verified_evidence_references
                    or not check_document_visibility(rows, trusted.scope, req_refs)
                    or evidence_verifier(trusted.subject_reference, trusted.scope, req_refs, trusted.evaluation_at)
                    is not True
                ):
                    add_finding(
                        IntegrationFinding(
                            source="evidence",
                            status="UNKNOWN",
                            code="request_evidence_access_denied",
                            references=tuple(sorted(req_refs)),
                        )
                    )
                    raise ValueError("request_evidence_access_denied")

            # Applicability input verification (inputs preserved only; exemptions deferred to Stage 4).
            app_refs = frozenset(ref for fact in app_inputs.facts for ref in fact.evidence_references)
            for fact in app_inputs.facts:
                if fact.availability == "conflict":
                    add_finding(
                        IntegrationFinding(
                            source="applicability",
                            status="CONFLICT",
                            code=f"applicability_conflict:{fact.factor}",
                            references=fact.evidence_references,
                        )
                    )
                    raise ValueError("applicability_fact_conflict")
            if app_refs:
                if (
                    not app_refs <= app_inputs.verified_evidence_references
                    or not check_document_visibility(rows, trusted.scope, app_refs)
                    or evidence_verifier(trusted.subject_reference, trusted.scope, app_refs, trusted.evaluation_at)
                    is not True
                ):
                    add_finding(
                        IntegrationFinding(
                            source="applicability",
                            status="UNKNOWN",
                            code="applicability_evidence_access_denied",
                            references=tuple(sorted(app_refs)),
                        )
                    )
                    raise ValueError("applicability_evidence_access_denied")

            return accepted, retained, py13_env.assessment.handling_tier, verified_outcome, req_refs

        accepted, retained, tier, outcome_summary, verified_req_refs = verify()

        for source, field in FIELDS.items():
            legacy = getattr(request, field)
            if legacy is not None and snapshot_digest(legacy) != snapshot_digest(accepted[source]):
                add_finding(IntegrationFinding(source=source, status="CONFLICT", code="legacy_upstream_context_mismatch"))
                raise ValueError("legacy_upstream_context_mismatch")

        prepared = PY16Request.model_validate(
            {
                **request.model_dump(mode="python"),
                **{field: accepted[source] for source, field in FIELDS.items()},
            }
        )
        response = assess_readiness(
            prepared,
            settings,
            _verified_outcome=outcome_summary,
            _verified_evidence_refs=verified_req_refs,
            _governed_exemptions=_governed_exemptions,
        )

        # Post-evaluation reauthorization and concurrent canonical/revocation check.
        _, retained, tier, outcome_summary, _ = verify()
        if session is not None and snapshot_digest(read_canonical_records(session, trusted.scope)) != digest:
            add_finding(IntegrationFinding(source="canonical", status="CONFLICT", code="canonical_context_changed"))
            raise ValueError("canonical_context_changed")

        visible_docs = tuple(
            doc
            for doc in rows.documents
            if doc.visibility == "SHARED"
            or (doc.visibility == "ORGANIZATION_PRIVATE" and doc.organization_id == trusted.scope.caller_organization_id)
        )
        canonical = {
            "scope": trusted.scope,
            "records": rows.model_copy(update={"documents": visible_docs}),
            "records_digest": digest,
        }
        upstream = {"context": trusted, "assessments": retained, "verified_outcome": outcome_summary}
        app_snapshot_data = {"inputs": app_inputs, "exemptions_evaluated": False}
    except Exception:
        if not any(item.status in {"UNKNOWN", "CONFLICT"} for item in findings):
            add_finding(IntegrationFinding(source="integration", status="UNKNOWN", code="scoped_readiness_unavailable"))
        response = PY16Response.model_validate(
            _fallback({"payload": request or payload}, [f"{f.source}:{f.code}" for f in findings])
        )
        tier = None
        outcome_summary = None
        canonical, upstream, app_snapshot_data = {}, {}, {}

    status = (
        "CONFLICT"
        if any(item.status == "CONFLICT" for item in findings)
        else ("UNKNOWN" if any(item.status == "UNKNOWN" for item in findings) else "READY")
    )
    values = {
        "assessment": response,
        "canonical": canonical,
        "upstream": upstream,
        "applicability": app_snapshot_data,
    }
    return ScopedReadinessResult(
        status=status,
        evaluation_at=response.assessment_timestamp,
        handling_tier=tier,
        verified_negotiation_outcome=outcome_summary,
        findings=tuple(findings),
        **{name + "_snapshot": snapshot_json(val) for name, val in values.items()},
        **{name + "_digest": snapshot_digest(val) for name, val in values.items()},
    )
