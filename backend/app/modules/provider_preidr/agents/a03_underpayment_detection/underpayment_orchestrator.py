
"""
A03 - Underpayment Detection Orchestrator

Responsibilities:
- Coordinate the A03 underpayment detection workflow.
- Consume an explicitly supplied persisted A02 analysis snapshot.
- Validate A02 snapshot and accepted remittance evidence.
- Extract trusted service-line payment evidence.
- Resolve verified contractual benchmarks for each service line.
- Invoke deterministic underpayment detection.
- Build structured findings.
- Return an immutable A03 assessment response.

Important boundaries:
- A03 must be explicitly invoked.
- A03 must never run automatically after A02.
- A03 must not recalculate A02 financial analysis.
- A03 must not use claim-level or transaction-level amounts as
  service-line payment evidence.
- CMS PUF and peer averages are reference signals only.
- Federal IDR eligibility belongs to A05.
- This orchestrator does not persist or modify A02 records.
- Benchmark records must be supplied by the caller from a trusted
  repository or service.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any, Iterable
from uuid import uuid4

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    validate_a02_evidence,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import (
    resolve_benchmarks,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.service_line_evidence_adapter import (
    adapt_service_line_evidence,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    DetectionStatus,
    LineDetectionInput,
    UnderpaymentDetectionEngine,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.finding_builder import (
    build_findings,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    A02AnalysisSnapshot,
    UnderpaymentAssessmentResponse,
    UnderpaymentAssessmentStatus,
)


class UnderpaymentOrchestrationError(Exception):
    """Raised when A03 orchestration cannot safely proceed."""


def _analysis_to_dict(analysis: Any) -> dict[str, Any]:
    """Convert an A02 snapshot model into a Python dictionary."""

    if isinstance(analysis, dict):
        return analysis

    if hasattr(analysis, "model_dump"):
        result = analysis.model_dump(mode="python")

        if isinstance(result, dict):
            return result

    raise UnderpaymentOrchestrationError(
        "A02 analysis must be a dictionary or Pydantic model."
    )


def _get_payer_identifier(
    source_snapshot: dict[str, Any],
) -> str:
    """Resolve the payer identifier from the nested A02 source claim."""

    claim = source_snapshot.get("claim")

    if not isinstance(claim, dict):
        raise UnderpaymentOrchestrationError(
            "A02 source snapshot does not contain claim information."
        )

    source_type = source_snapshot.get("source_type")

    if source_type in {"STAGED_INTAKE", "CANONICAL_CLAIM"}:
        payer_identifier = claim.get("payer_organization_id")

    elif source_type == "CANONICAL_DISPUTE":
        payer_identifier = claim.get("opposing_organization_id")

    else:
        raise UnderpaymentOrchestrationError(
            "Unsupported A02 source type."
        )

    if (
        not isinstance(payer_identifier, str)
        or not payer_identifier.strip()
    ):
        raise UnderpaymentOrchestrationError(
            "A02 source snapshot does not contain a valid payer identifier."
        )

    return payer_identifier.strip()


def _parse_service_date(value: Any) -> date:
    """Parse a date-only service date from the A02 source snapshot."""

    if isinstance(value, datetime):
        raise UnderpaymentOrchestrationError(
            "A02 service date must be a date, not a datetime."
        )

    if isinstance(value, date):
        return value

    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass

    raise UnderpaymentOrchestrationError(
        "A02 service line contains an invalid service date."
    )


def _assessment_status(
    detection_status: DetectionStatus,
) -> UnderpaymentAssessmentStatus:
    """Map deterministic detection status to the response status."""

    if detection_status in {
        DetectionStatus.POTENTIAL_UNDERPAYMENT,
        DetectionStatus.NO_UNDERPAYMENT_DETECTED,
    }:
        return UnderpaymentAssessmentStatus.COMPLETED

    if detection_status == DetectionStatus.PARTIAL_ASSESSMENT:
        return UnderpaymentAssessmentStatus.PARTIAL

    if detection_status == DetectionStatus.INSUFFICIENT_EVIDENCE:
        return UnderpaymentAssessmentStatus.INSUFFICIENT_DATA

    raise UnderpaymentOrchestrationError(
        f"Unsupported detection status: {detection_status}"
    )


def _build_summary(
    detection_status: DetectionStatus,
    *,
    total_lines: int,
    assessed_lines: int,
    underpayment_lines: int,
    insufficient_lines: int,
) -> str:
    """Create a factual assessment summary from detection counts."""

    if detection_status == DetectionStatus.POTENTIAL_UNDERPAYMENT:
        outcome = (
            "Potential contractual underpayment was identified. "
            "Human review is required."
        )

    elif detection_status == DetectionStatus.NO_UNDERPAYMENT_DETECTED:
        outcome = (
            "No potential underpayment was detected among the "
            "assessed service lines."
        )

    elif detection_status == DetectionStatus.PARTIAL_ASSESSMENT:
        outcome = (
            "The assessment was partially completed. Some service lines "
            "could not be reliably assessed."
        )

    else:
        outcome = (
            "Insufficient evidence was available to complete a reliable "
            "underpayment assessment."
        )

    return (
        f"{outcome} "
        f"Total service lines: {total_lines}. "
        f"Assessed lines: {assessed_lines}. "
        f"Potential underpayment lines: {underpayment_lines}. "
        f"Lines with insufficient evidence: {insufficient_lines}."
    )


class UnderpaymentOrchestrator:
    """
    Coordinate the complete A03 underpayment assessment.

    The caller must explicitly invoke assess().

    Contractual benchmarks and reference signals are supplied by the
    caller. This class does not query the database or retrieve contracts.
    """

    def __init__(
        self,
        *,
        detection_engine: UnderpaymentDetectionEngine | None = None,
    ) -> None:
        self.detection_engine = (
            detection_engine or UnderpaymentDetectionEngine()
        )

    def assess(
        self,
        *,
        analysis_snapshot: A02AnalysisSnapshot | dict[str, Any],
        contractual_benchmarks: Iterable[Any],
        reference_signals: Iterable[Any] | None = None,
    ) -> UnderpaymentAssessmentResponse:
        """
        Explicitly execute A03 against one persisted A02 analysis.

        Args:
            analysis_snapshot:
                Exact persisted A02 analysis snapshot.

            contractual_benchmarks:
                Candidate contractual benchmark records supplied by
                a trusted caller or repository.

            reference_signals:
                Optional non-contractual contextual reference records.

        Returns:
            UnderpaymentAssessmentResponse.

        Raises:
            UnderpaymentOrchestrationError:
                If the supplied A02 snapshot or orchestration inputs
                cannot safely be processed.
        """

        # ---------------------------------------------------------
        # Step 1: Validate and normalize the A02 snapshot.
        # ---------------------------------------------------------

        try:
            analysis_dict = _analysis_to_dict(analysis_snapshot)

            analysis = A02AnalysisSnapshot.model_validate(
                analysis_dict
            )

        except UnderpaymentOrchestrationError:
            raise

        except Exception as exc:
            raise UnderpaymentOrchestrationError(
                f"Invalid A02 analysis snapshot: {exc}"
            ) from exc

        if analysis.analysis_status != "COMPLETED":
            raise UnderpaymentOrchestrationError(
                "A03 requires a completed A02 analysis."
            )

        source_snapshot = analysis.source_snapshot

        payer_identifier = _get_payer_identifier(
            source_snapshot
        )

        source_lines = source_snapshot.get("lines")

        if not isinstance(source_lines, list):
            raise UnderpaymentOrchestrationError(
                "A02 source snapshot lines must be a list."
            )

        # Materialize candidate iterables once so each line receives
        # the same complete candidate set.
        benchmarks = tuple(contractual_benchmarks)
        references = tuple(reference_signals or ())

        # ---------------------------------------------------------
        # Step 2: Validate accepted A02 remittance evidence.
        # ---------------------------------------------------------

        evidence_validation = validate_a02_evidence(
            analysis
        )

        # ---------------------------------------------------------
        # Step 3: Adapt original service-line remittance evidence.
        # ---------------------------------------------------------

        adapter_result = adapt_service_line_evidence(
            analysis,
            evidence_validation,
        )

        payment_evidence_by_line: dict[int, list[Any]] = defaultdict(list)

        for payment_evidence in adapter_result.payment_evidence:
            payment_evidence_by_line[
                payment_evidence.line_number
            ].append(payment_evidence)

        # ---------------------------------------------------------
        # Step 4: Resolve contractual benchmarks per service line.
        # ---------------------------------------------------------

        line_inputs: list[LineDetectionInput] = []

        resolved_reference_signals: dict[str, Any] = {}

        benchmark_limitations: list[str] = []

        for source_line in source_lines:

            if not isinstance(source_line, dict):
                raise UnderpaymentOrchestrationError(
                    "An A02 source line is not a dictionary."
                )

            line_number = source_line.get("line_number")

            if (
                isinstance(line_number, bool)
                or not isinstance(line_number, int)
                or line_number < 1
            ):
                raise UnderpaymentOrchestrationError(
                    "A02 source line contains an invalid line number."
                )

            service_code = source_line.get("service_code")

            if (
                not isinstance(service_code, str)
                or not service_code.strip()
            ):
                # The detection engine will report this line as
                # insufficient evidence if no input is supplied.
                continue

            service_date = _parse_service_date(
                source_line.get("service_date")
            )

            currency = source_line.get("currency")

            if (
                not isinstance(currency, str)
                or not currency.strip()
            ):
                continue

            line_payment_evidence = payment_evidence_by_line.get(
                line_number,
                [],
            )

            # Multiple accepted service-line records for one A02 line
            # are not combined or summed.
            if len(line_payment_evidence) != 1:
                if len(line_payment_evidence) > 1:
                    benchmark_limitations.append(
                        f"Line {line_number}: multiple accepted "
                        "service-line payment records were found. "
                        "No record was selected or aggregated."
                    )
                continue

            payment_evidence = line_payment_evidence[0]

            line_modifiers = getattr(payment_evidence, "modifiers", ())

            resolution = resolve_benchmarks(
                benchmarks=benchmarks,
                payer_identifier=payer_identifier,
                provider_identifier=None,
                service_code=service_code,
                modifiers=line_modifiers,
                service_date=service_date,
                currency=currency,
                reference_signals=references,
            )

            benchmark_limitations.extend(
                resolution.limitations
            )

            if resolution.errors:
                benchmark_limitations.extend(
                    resolution.errors
                )

            for signal in resolution.reference_signals:
                reference_key = str(signal.reference_id)

                resolved_reference_signals[
                    reference_key
                ] = signal

            # Only a unique verified contractual benchmark is eligible.
            if not resolution.has_verified_benchmark:
                continue

            line_inputs.append(
                LineDetectionInput(
                    line_number=line_number,
                    service_code=service_code.strip(),
                    payer_identifier=payer_identifier,
                    service_date=service_date,
                    benchmark_resolution=resolution,
                    payment_evidence=payment_evidence,
                    provider_identifier=None,
                    modifiers=line_modifiers,
                )
            )

        # ---------------------------------------------------------
        # Step 5: Run deterministic A03 detection.
        # ---------------------------------------------------------

        try:
            detection_result = self.detection_engine.detect(
                analysis_snapshot=analysis,
                evidence_validation=evidence_validation,
                line_inputs=tuple(line_inputs),
            )

        except Exception as exc:
            raise UnderpaymentOrchestrationError(
                f"A03 detection could not be completed: {exc}"
            ) from exc

        # ---------------------------------------------------------
        # Step 6: Build structured findings.
        # ---------------------------------------------------------

        try:
            findings = build_findings(
                detection_result
            )

        except Exception as exc:
            raise UnderpaymentOrchestrationError(
                f"A03 finding construction failed: {exc}"
            ) from exc

        # ---------------------------------------------------------
        # Step 7: Build response limitations.
        # ---------------------------------------------------------

        limitations = list(
            detection_result.limitations
        )

        limitations.extend(
            adapter_result.limitations
        )

        limitations.extend(
            adapter_result.errors
        )

        limitations.extend(
            benchmark_limitations
        )

        # Preserve order while removing duplicate limitation text.
        unique_limitations = tuple(
            dict.fromkeys(
                item
                for item in limitations
                if isinstance(item, str) and item.strip()
            )
        )

        # ---------------------------------------------------------
        # Step 8: Construct the final assessment response.
        # ---------------------------------------------------------

        response_status = _assessment_status(
            detection_result.status
        )

        summary = _build_summary(
            detection_result.status,
            total_lines=len(detection_result.line_results),
            assessed_lines=detection_result.lines_assessed,
            underpayment_lines=(
                detection_result.lines_with_potential_underpayment
            ),
            insufficient_lines=(
                detection_result.lines_with_insufficient_evidence
            ),
        )

        try:
            return UnderpaymentAssessmentResponse(
                assessment_id=uuid4(),
                status=response_status,
                analysis_id=detection_result.analysis_id,
                analysis_version=detection_result.analysis_version,
                source_snapshot_hash=(
                    detection_result.source_snapshot_hash
                ),
                findings=findings,
                reference_signals=tuple(
                    resolved_reference_signals.values()
                ),
                summary=summary,
                limitations=unique_limitations,
                assessed_at=datetime.now(timezone.utc),
                federal_idr_eligibility_assessed=False,
            )

        except Exception as exc:
            raise UnderpaymentOrchestrationError(
                f"A03 response validation failed: {exc}"
            ) from exc


def assess_underpayment(
    *,
    analysis_snapshot: A02AnalysisSnapshot | dict[str, Any],
    contractual_benchmarks: Iterable[Any],
    reference_signals: Iterable[Any] | None = None,
    detection_engine: UnderpaymentDetectionEngine | None = None,
) -> UnderpaymentAssessmentResponse:
    """
    Functional entry point for explicitly invoking A03.

    This function does not run automatically after A02.
    """

    orchestrator = UnderpaymentOrchestrator(
        detection_engine=detection_engine,
    )

    return orchestrator.assess(
        analysis_snapshot=analysis_snapshot,
        contractual_benchmarks=contractual_benchmarks,
        reference_signals=reference_signals,
    )
