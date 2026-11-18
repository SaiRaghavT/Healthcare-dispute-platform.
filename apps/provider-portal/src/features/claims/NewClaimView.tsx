import { ClaimEvidenceWorkflow } from "./ClaimEvidenceWorkflow";
import { useEffect, useRef, useState } from "react";
import { canonicalClaimService } from "../../services/canonicalClaimService";
import { claimIntakeMonitorService, type IntakeMonitorDetail, type IntakeMonitorPage } from "../../services/claimIntakeMonitorService";

const pageSize = 25;
const panel = "rounded-xl border border-slate-200 bg-white p-5";
const button = "rounded-md border border-slate-300 px-3 py-2 text-sm font-semibold text-[#16325b] hover:bg-slate-100 disabled:opacity-50";
const readable = (status: string) => status.toLowerCase().replaceAll("_", " ");
const dateTime = (value: string | null | undefined) => value ? new Date(value).toLocaleString() : "Unavailable";
const amount = (value: string | number | null | undefined, currency: string | null | undefined) =>
  value == null ? "Unavailable" : [value, currency].filter((part) => part != null).join(" ");
const message = (error: unknown) => error instanceof Error ? error.message : "The request failed.";

function Evidence({ label, value }: { label: string; value: unknown }) {
  return (
    <details className="rounded-md border border-slate-200 p-3">
      <summary className="cursor-pointer font-medium">{label}</summary>
      {value == null || (Array.isArray(value) && value.length === 0) ? (
        <p className="mt-2 text-slate-500">Unavailable</p>
      ) : <pre className="mt-3 max-h-80 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(value, null, 2)}</pre>}
    </details>
  );
}

export function NewClaimView({ canAnalyze, canViewAnalysis, disputeId, registeredIntakeId, onBack, onOpenDisputeClaim, permissions = [] }: {
  canAnalyze: boolean;
  canViewAnalysis?: boolean;
  disputeId?: string | null;
  registeredIntakeId?: string;
  onBack?: () => void;
  onOpenDisputeClaim?: (claimId: string, disputeId: string) => void;
  permissions?: readonly string[];
}) {
  const [page, setPage] = useState<Pick<IntakeMonitorPage, "items" | "total">>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState(registeredIntakeId);
  const [detail, setDetail] = useState<IntakeMonitorDetail>();
  const [listError, setListError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const detailsPanel = useRef<HTMLDivElement>(null);
  const lastClaimButton = useRef<HTMLButtonElement>(null);
  const [lastClaimId, setLastClaimId] = useState<string>();

  useEffect(() => {
    if (selected && !registeredIntakeId) {
      detailsPanel.current?.focus({ preventScroll: true });
      detailsPanel.current?.scrollIntoView({ block: "start" });
    }
  }, [selected, registeredIntakeId]);

  useEffect(() => {
    if (registeredIntakeId) return;
    let cancelled = false;
    claimIntakeMonitorService.listExplorer(pageSize, offset).then(
      (result) => { if (!cancelled) setPage(result); },
      (error: unknown) => { if (!cancelled) setListError(message(error)); },
    );
    return () => { cancelled = true; };
  }, [offset, refresh, registeredIntakeId]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    claimIntakeMonitorService.detail(selected).then(
      (result) => { if (!cancelled) setDetail(result); },
      (error: unknown) => { if (!cancelled) setDetailError(message(error)); },
    );
    return () => { cancelled = true; };
  }, [selected, refresh]);

  function select(id: string) {
    if (id === selected) return;
    setDetail(undefined);
    setDetailError("");
    setFeedback("");
    setReason("");
    setLastClaimId(id);
    setSelected(id);
  }

  function returnToReceipts() {
    setSelected(undefined);
    setDetail(undefined);
    setDetailError("");
    setFeedback("");
    requestAnimationFrame(() => lastClaimButton.current?.focus());
  }

  function reload() {
    setPage(undefined);
    setDetail(undefined);
    setListError("");
    setDetailError("");
    setRefresh((value) => value + 1);
  }

  async function perform(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setFeedback("");
    try {
      await action();
      setFeedback(success);
      setReason("");
      reload();
    } catch (error) {
      setFeedback(message(error));
    } finally {
      setBusy(false);
    }
  }

  const intake = detail?.intake;
  const source = detail?.source_claim;
  const provider = intake?.provider_organization_id;
  const registration = detail?.registrations.find((row) => row.intake_id === intake?.intake_id);
  return (
    <div className="space-y-5 text-sm text-slate-800">
      {registeredIntakeId && <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[#16325b]">Claim details</h1>
          {onBack && <button className="mt-1 text-blue-800 underline" onClick={onBack}>Back to Claims Explorer</button>}
        </div>
        <button className={button} onClick={reload} disabled={busy}>Refresh</button>
      </header>}

      {listError && <p role="alert">{listError}</p>}
      {!registeredIntakeId && !page && !listError && <p role="status">Loading claim intake…</p>}
      {page && !selected && <>
        <section className={panel}>
          <h2 className="text-lg font-semibold text-[#16325b]">Received claims</h2>
          {page.items.length === 0 ? <p>Awaiting Data</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-left">
                <thead className="border-b"><tr>{["External claim", "Source", "Received", "Intake status"].map((label) => <th scope="col" className="p-2" key={label}>{label}</th>)}</tr></thead>
                <tbody>{page.items.map((row) => (
                  <tr key={row.intake_id} className={row.intake_id === selected ? "bg-sky-50" : "border-b border-slate-100"}>
                    <td className="p-2"><button type="button" ref={row.intake_id === lastClaimId ? lastClaimButton : undefined} className="font-semibold text-blue-800 underline" disabled={busy} aria-pressed={row.intake_id === selected} onClick={() => select(row.intake_id)}>{row.source_claim_id}</button></td>
                    <td className="p-2">{row.source_system}</td><td className="p-2">{dateTime(row.claim_received_date)}</td><td className="p-2 capitalize">{readable(row.intake_status)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          {page.total > pageSize && <div className="mt-3 flex items-center gap-3">
            <button className={button} disabled={offset === 0} onClick={() => { setPage(undefined); setOffset(offset - pageSize); }}>Previous</button>
            <span>{offset + 1}–{offset + page.items.length} of {page.total}</span>
            <button className={button} disabled={offset + pageSize >= page.total} onClick={() => { setPage(undefined); setOffset(offset + pageSize); }}>Next</button>
          </div>}
        </section>
      </>}

      {selected && <div ref={detailsPanel} tabIndex={-1} className="scroll-mt-4 space-y-3" aria-label="Claim details">
        {!registeredIntakeId && <button type="button" className={button} onClick={returnToReceipts} disabled={busy}>Back to received claims</button>}
        {detailError && <div role="alert" className={panel}>
          <p>Unable to load claim details. {detailError}</p>
          <button type="button" className={button + " mt-2"} onClick={reload}>Retry</button>
        </div>}
        {selected && !detail && !detailError && <p role="status">Loading claim details…</p>}
        {detail && intake && source && <section className={panel} aria-label="Selected claim">
          <h2 className="text-lg font-semibold text-[#16325b]">Claim {source.selected_business_identifier?.value ?? intake.source_claim_id}</h2>
          <dl className="my-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {[
              ["Source resource ID", intake.source_claim_id], ["Source system", intake.source_system], ["Provider organization", provider],
              ["Patient reference", source.patient_reference ?? intake.patient_id], ["Provider reference", source.provider_reference ?? provider],
              ["Payer reference", source.payer_reference ?? intake.payer_organization_id], ["Claim type", intake.claim_type],
              ["Source claim status", intake.claim_status], ["Service date", source.date_of_service ?? intake.date_of_service],
              ["Original billed charges", amount(source.billed_amount ?? intake.billed_amount, source.currency ?? intake.currency)],
              ["Intake status", detail.review_events.some((event) => event.automatic_registration)
                ? "Registered automatically" : readable(intake.intake_status)],
              ["Canonical registration", registration ? registration.canonical_claim_id : intake.linked_dispute_claim_id ?? "Pending registration"],
              ["A02 readiness", detail.a02_ready ? "Ready" : registration ? "Awaiting accepted payer remittance" : "Awaiting internal registration"],
            ].map(([label, value]) => <div key={label}><dt className="text-slate-500">{label}</dt><dd className="break-words font-medium">{value ?? "Unavailable"}</dd></div>)}
          </dl>
          {intake.linked_dispute_claim_id && intake.linked_dispute_id && onOpenDisputeClaim && (
            <button type="button" className={button} onClick={() => {
              const { linked_dispute_claim_id: claimId, linked_dispute_id: disputeId } = intake;
              if (claimId && disputeId) onOpenDisputeClaim(claimId, disputeId);
            }}>Open linked dispute claim</button>
          )}
          <ClaimEvidenceWorkflow
            key={intake.intake_id}
            provider={provider}
            claimId={registration?.canonical_claim_id}
            ready={detail.a02_ready}
            canAssociate={permissions.includes("claim:import") || permissions.includes("remittance:review")}
            canAnalyze={canAnalyze}
            canViewAnalysis={canViewAnalysis ?? permissions.includes("analysis:view")}
            canAssess={permissions.includes("underpayment:execute")}
            canViewAssessment={permissions.includes("underpayment:view")}
            onAssociated={reload}
          />
          <h3 className="font-semibold">Service lines</h3>
          <div className="my-2 overflow-x-auto">
            <table className="w-full text-left">
              <thead className="border-b"><tr>{["Line", "Procedure code", "Modifiers", "Service dates", "Original billed charges"].map((label) => <th scope="col" className="p-2" key={label}>{label}</th>)}</tr></thead>
              <tbody>{(source.lines ?? intake.lines).map((line) => (
                <tr className="border-b border-slate-100" key={line.line_number}>
                  <td className="p-2">{line.line_number}</td><td className="p-2">{line.service_code ?? "Unavailable"}</td>
                  <td className="p-2">{"modifier_concepts" in line ? line.modifier_concepts?.flatMap((concept) =>
                    concept.selected?.code ? [concept.selected.code] : concept.coding.flatMap((coding) => coding.code ? [coding.code] : [])
                  ).join(", ") || "—" : "Unavailable"}</td>
                  <td className="p-2">{line.service_date ?? ("service_period" in line && line.service_period
                    ? [line.service_period.start, line.service_period.end].filter(Boolean).join(" to ") : "Unavailable")}</td>
                  <td className="p-2">{amount(line.source_net_amount, line.currency)}</td>
                </tr>
              ))}</tbody>
            </table>
            {(source.lines ?? intake.lines).length === 0 && <p className="p-2 text-slate-500">No service lines recorded.</p>}
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            <Evidence label="Diagnoses" value={source.diagnoses} />
            <Evidence label="Source provenance" value={source.provenance} />
            <Evidence label="Validation results" value={intake.validation_result} />
            <Evidence label="Duplicate findings" value={intake.duplicate_result} />
            <Evidence label="Source receipt history" value={detail.related_receipts} />
            <Evidence label="Review and registration history" value={detail.review_events} />
            <Evidence label="Canonical revision history" value={detail.registrations} />
          </div>
          <h3 className="mt-4 font-semibold">Accepted payer adjudication and remittance</h3>
          {detail.adjudications.length === 0 && <p className="mt-1 text-slate-600">Awaiting accepted payer evidence.</p>}
          <ul className="mt-2 space-y-2">
            {detail.adjudications.map((row) => {
              const evidence = row.evidence;
              return <li key={row.adjudication_id} className="space-y-2 rounded-md border border-slate-200 p-3">
                <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  <div><dt>Payer claim ID</dt><dd>{evidence.payer_claim_control_number ?? "Unavailable"}</dd></div>
                  <div><dt>Payer status code</dt><dd>{evidence.claim_status_code ?? "Unavailable"}</dd></div>
                  <div><dt>Payer-reported allowed</dt><dd>{amount(evidence.payer_reported_allowed_amount?.amount, evidence.payer_reported_allowed_amount?.currency)}</dd></div>
                  <div><dt>Payer paid</dt><dd>{amount(evidence.payer_paid_amount?.amount, evidence.payer_paid_amount?.currency)}</dd></div>
                </dl>
                <Evidence label={row.active_for_payment ? "Active remittance details and CARC/RARC" : "Historical remittance details and CARC/RARC"} value={evidence} />
              </li>;
            })}
          </ul>
          {registration && provider && disputeId && (permissions.includes("claim:import") || permissions.includes("claim:view")) && (
            <form className="mt-4 space-y-2" onSubmit={(event) => {
              event.preventDefault();
              void perform(
                () => canonicalClaimService.linkDispute(provider, registration.canonical_claim_id, disputeId, reason.trim()),
                "Registered claim linked to the existing dispute.",
              );
            }}>
              <label className="block">Reason for linking this claim
                <textarea className="mt-1 block w-full rounded border border-slate-300 p-2" maxLength={2000} value={reason} onChange={(event) => setReason(event.target.value)} required />
              </label>
              <button className={button} disabled={busy || !reason.trim()}>Link to existing dispute</button>
            </form>
          )}
        </section>}
        {feedback && <p role="status" className={panel}>{feedback}</p>}
      </div>}
    </div>
  );
}
