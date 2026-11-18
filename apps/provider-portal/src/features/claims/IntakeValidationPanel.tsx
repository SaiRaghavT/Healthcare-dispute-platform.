import { StatusBadge } from "../../components/common/StatusBadge";
import {
  classifyIntakeCategory,
  formatBusinessValidationIssue,
  formatReferenceValidationIssue,
  getIntakeValidationDisplayMeta,
  getReferenceEntityDisplayMeta,
  type DuplicateMatchTarget,
  type StructuredValidationIssue,
} from "../../utils/businessMapping";
import type {
  ClaimIntakeDetailResponse,
  SourceType,
} from "../../types/providerPreidr";
import { maskIdentifier } from "../../utils/format";

interface RawValidationIssue {
  code?: string;
  field?: string;
  message?: string;
}

interface RawValidationSection {
  is_valid?: boolean;
  reference_status?: string;
  errors?: RawValidationIssue[];
  warnings?: RawValidationIssue[];
}

interface RawDuplicateCandidate {
  existing_claim_id?: string;
  candidate_type?: string;
  candidate_id?: string;
  match_type?: string;
  confidence?: string;
  reasons?: string[];
}

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function ValidationIssuesTable({
  items,
  developerMode,
  fieldHeader = "Field",
}: {
  items: StructuredValidationIssue[];
  developerMode: boolean;
  fieldHeader?: string;
}) {
  return (
    <div className="mt-3 overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-xs">
        <thead className="bg-slate-50 text-left font-semibold text-slate-600">
          <tr>
            <th className="px-3 py-2">{fieldHeader}</th>
            <th className="px-3 py-2">Issue</th>
            <th className="px-3 py-2">Severity</th>
            <th className="px-3 py-2">Resolution Guidance</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((item, idx) => (
            <tr key={`${item.rawField}-${idx}`} className="align-top">
              <td className="px-3 py-2.5 font-medium text-slate-900">
                <div>{item.fieldLabel}</div>
                {developerMode && (
                  <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                    {item.rawField}
                    {item.code ? ` · ${item.code}` : ""}
                  </div>
                )}
              </td>
              <td className="px-3 py-2.5 text-slate-800">{item.issue}</td>
              <td className="px-3 py-2.5 whitespace-nowrap">
                <StatusBadge
                  value={item.severity === "BLOCKING" ? "FAILED" : "INFO"}
                  tone={item.tone}
                >
                  {item.severityLabel}
                </StatusBadge>
              </td>
              <td className="px-3 py-2.5 text-slate-600">
                {item.resolutionGuidance}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function IntakeValidationPanel({
  staged,
  developerMode = false,
  maskSensitiveRefs = true,
  duplicateMatches = {},
  onOpenMatchingClaim,
}: {
  staged: Pick<
    ClaimIntakeDetailResponse,
    | "intake_status"
    | "reference_status"
    | "reference_summary"
    | "linked_dispute_id"
    | "patient_id"
    | "provider_organization_id"
    | "payer_organization_id"
    | "validation_result"
    | "duplicate_result"
  > &
  Partial<
    Pick<
      ClaimIntakeDetailResponse,
      | "billed_amount"
      | "allowed_amount"
      | "paid_amount"
      | "a02_eligible"
      | "a02_ineligible_reason"
    >
  >;
  developerMode?: boolean;
  maskSensitiveRefs?: boolean;
  duplicateMatches?: Record<string, DuplicateMatchTarget>;
  onOpenMatchingClaim?: (
    sourceType: SourceType,
    sourceId: string,
    disputeId?: string
  ) => void;
}) {
  const validationObj = (staged.validation_result ?? {}) as Record<string, unknown>;
  const duplicateObj = (staged.duplicate_result ?? {}) as Record<string, unknown>;
  const busObj = (validationObj.business_validation ?? {}) as RawValidationSection;
  const refObj = (validationObj.reference_validation ?? {}) as RawValidationSection;

  const busErrors = Array.isArray(busObj.errors) ? busObj.errors : [];
  const busWarnings = Array.isArray(busObj.warnings) ? busObj.warnings : [];
  const refErrors = Array.isArray(refObj.errors) ? refObj.errors : [];
  const refWarnings = Array.isArray(refObj.warnings) ? refObj.warnings : [];
  const dupCandidates = Array.isArray(duplicateObj.candidates)
    ? (duplicateObj.candidates as RawDuplicateCandidate[])
    : [];

  const structuredBusinessIssues: StructuredValidationIssue[] = [
    ...busErrors.map((err) => formatBusinessValidationIssue(err, "BLOCKING")),
    ...busWarnings.map((warn) => formatBusinessValidationIssue(warn, "INFO")),
  ];
  const structuredRefIssues: StructuredValidationIssue[] = [
    ...refErrors.map((err) => formatReferenceValidationIssue(err, "BLOCKING")),
    ...refWarnings.map((warn) => formatReferenceValidationIssue(warn, "INFO")),
  ];

  const valMeta = getIntakeValidationDisplayMeta(
    staged.intake_status,
    staged.reference_status ?? refObj.reference_status ?? null
  );
  const category = classifyIntakeCategory({
    sourceType: "STAGED",
    staged: {
      ...staged,
      billed_amount: staged.billed_amount ?? null,
      allowed_amount: staged.allowed_amount ?? null,
      paid_amount: staged.paid_amount ?? null,
    },
    canonical: null,
  });
  const refSummary = staged.reference_summary;

  const entityRefs = [
    {
      key: "patient",
      title: "Patient Reference",
      status:
        refSummary?.patient_status ??
        (staged.patient_id ? "RESOLVED" : "MISSING"),
      resolvedId: staged.patient_id,
    },
    {
      key: "provider",
      title: "Provider Reference",
      status:
        refSummary?.provider_status ??
        (staged.provider_organization_id ? "RESOLVED" : "MISSING"),
      resolvedId: staged.provider_organization_id,
    },
    {
      key: "payer",
      title: "Payer Reference",
      status:
        refSummary?.payer_status ??
        (staged.payer_organization_id ? "RESOLVED" : "MISSING"),
      resolvedId: staged.payer_organization_id,
    },
  ];

  return (
    <div className="mt-4 space-y-4">
      {/* Intake Classification & Financial Completeness Separation */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-semibold text-slate-900">
            Intake Classification &amp; A02 Eligibility
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge value={category.key} tone={category.tone}>
              {category.label}
            </StatusBadge>
            <StatusBadge
              value={category.a02Eligible ? "ELIGIBLE" : "BLOCKED"}
              tone={category.a02Eligible ? "emerald" : "rose"}
            >
              {category.a02Eligible ? "A02 Analysis Permitted" : "A02 Analysis Blocked"}
            </StatusBadge>
          </div>
        </div>
        <p className="mt-2 text-slate-700">{category.explanation}</p>
        {category.hasMissingFinancialInfo && category.missingFinancialNote && (
          <div className="mt-2.5 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-[11px] text-sky-900">
            <strong>Financial Completeness Notice:</strong> {category.missingFinancialNote}
          </div>
        )}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <div className="font-semibold text-slate-900">Overall Intake Status</div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <StatusBadge value={valMeta.value} tone={valMeta.tone}>
              {valMeta.label}
            </StatusBadge>
            {staged.linked_dispute_id === null && (
              <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                Pre-Dispute Claim (Unlinked)
              </span>
            )}
          </div>
          {refSummary?.description && (
            <p className="mt-2 text-slate-700">{refSummary.description}</p>
          )}
          <div className="mt-3 grid gap-2 sm:grid-cols-3">
            {entityRefs.map((entity) => {
              const meta = getReferenceEntityDisplayMeta(entity.status);
              return (
                <div
                  key={entity.key}
                  className="rounded border border-slate-200 bg-white p-2.5"
                >
                  <div className="text-[10px] font-medium text-slate-500">
                    {entity.title}
                  </div>
                  <div className="mt-1">
                    <StatusBadge value={meta.status} tone={meta.tone}>
                      {meta.label}
                    </StatusBadge>
                  </div>
                  {developerMode && entity.resolvedId && (
                    <div className="mt-1 truncate font-mono text-[10px] text-slate-500">
                      {maskIdentifier(entity.resolvedId, maskSensitiveRefs)}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-semibold text-slate-900">Duplicate Screening</div>
            {Boolean(duplicateObj.is_duplicate) ? (
              <StatusBadge value="DUPLICATE_REVIEW" tone="amber">
                Potential Duplicate
              </StatusBadge>
            ) : (
              <StatusBadge value="NO_DUPLICATE" tone="emerald">
                No Match Flagged
              </StatusBadge>
            )}
          </div>
          <p className="mt-2 text-slate-700">
            {duplicateObj.is_duplicate
              ? "Potential matching claims were flagged for reviewer attention. Potential Duplicate is tracked independently from mandatory validation, never automatically merges or deletes claims, and leaves A02 analysis permitted."
              : "No duplicate candidates flagged during intake."}
          </p>
          {dupCandidates.length > 0 && (
            <ul className="mt-2.5 space-y-2">
              {dupCandidates.map((cand, idx) => {
                const candidateKey =
                  cand.existing_claim_id ?? cand.candidate_id ?? "";
                const displayRef = candidateKey
                  ? UUID_REGEX.test(candidateKey) && !developerMode
                    ? maskIdentifier(candidateKey, maskSensitiveRefs)
                    : candidateKey
                  : "Matched Claim Reference Unavailable";
                const match = candidateKey
                  ? duplicateMatches[candidateKey]
                  : undefined;
                const canOpen = Boolean(
                  match?.retrievable &&
                    match.sourceType &&
                    match.sourceId &&
                    onOpenMatchingClaim
                );
                const matchMethodLabel =
                  cand.match_type === "EXACT_SOURCE_ID"
                    ? "Exact Source Claim ID Match"
                    : cand.match_type === "ATTRIBUTE_MATCH"
                    ? "Matching Claim Attributes"
                    : cand.match_type ?? "Candidate Match";

                return (
                  <li
                    key={`${candidateKey || "cand"}-${idx}`}
                    className="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-[11px] text-amber-950"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="font-semibold text-slate-900">
                          {displayRef}
                        </span>
                        <span className="ml-2 text-amber-900">
                          · {matchMethodLabel}
                        </span>
                      </div>
                      <StatusBadge
                        value={`CONFIDENCE_${cand.confidence ?? "MEDIUM"}`}
                        tone={cand.confidence === "HIGH" ? "rose" : "amber"}
                      >
                        {cand.confidence ?? "MEDIUM"} Confidence
                      </StatusBadge>
                    </div>

                    {Array.isArray(cand.reasons) && cand.reasons.length > 0 && (
                      <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-amber-900">
                        {cand.reasons.map((reason, rIdx) => (
                          <li key={rIdx}>{reason}</li>
                        ))}
                      </ul>
                    )}

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-amber-200/70 pt-2">
                      {canOpen ? (
                        <button
                          type="button"
                          onClick={() =>
                            onOpenMatchingClaim!(
                              match!.sourceType!,
                              match!.sourceId!,
                              match!.disputeId
                            )
                          }
                          className="rounded-md border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-[#16325b] hover:bg-amber-100"
                        >
                          View Matching Claim
                        </button>
                      ) : (
                        <span className="text-[11px] text-amber-900">
                          {match?.unavailableReason ??
                            "Matching claim details cannot be retrieved via available intake read endpoints."}
                        </span>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      {/* Business Validation (Full Width Structured View) */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="font-semibold text-slate-900">
              Business Validation Details
            </div>
            <p className="mt-0.5 text-[11px] text-slate-600">
              {busErrors.length === 0
                ? "All mandatory business validation checks passed. Any items marked Informational (Non-Blocking) do not prevent staging or A02 analysis."
                : "One or more mandatory business validation rules failed. Correct blocking fields at source before running A02 analysis."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <StatusBadge
              value={busErrors.length === 0 ? "PASSED" : "FAILED"}
              tone={busErrors.length === 0 ? "emerald" : "rose"}
            >
              Mandatory Failures: {busErrors.length}
            </StatusBadge>
            <StatusBadge
              value="INFO_COUNT"
              tone={busWarnings.length > 0 ? "sky" : "slate"}
            >
              Informational Notices: {busWarnings.length}
            </StatusBadge>
          </div>
        </div>

        {structuredBusinessIssues.length === 0 ? (
          <p className="mt-3 text-emerald-700">
            No business validation errors or informational notices recorded.
          </p>
        ) : (
          <ValidationIssuesTable
            items={structuredBusinessIssues}
            developerMode={developerMode}
            fieldHeader="Field"
          />
        )}
      </div>

      {/* Entity Reference Validation (Full Width Structured View) */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-semibold text-slate-900">
            Entity Reference Validation Details
          </div>
          <StatusBadge
            value={refErrors.length === 0 ? "RESOLVED" : "FAILED"}
            tone={refErrors.length === 0 ? "emerald" : "rose"}
          >
            {refErrors.length === 0
              ? "All Required References Resolved"
              : `${refErrors.length} Reference Failure(s)`}
          </StatusBadge>
        </div>

        {structuredRefIssues.length === 0 ? (
          <p className="mt-2 text-emerald-700">
            Patient, provider, and payer directory references resolved cleanly.
          </p>
        ) : (
          <ValidationIssuesTable
            items={structuredRefIssues}
            developerMode={developerMode}
            fieldHeader="Entity Reference"
          />
        )}
      </div>
    </div>
  );
}

