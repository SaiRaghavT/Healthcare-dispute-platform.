import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ArrowUpDown, Check, CircleAlert, FileCheck2, FileSearch, Search, ShieldCheck } from "lucide-react";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { LoadingState } from "../../components/common/LoadingState";
import { OperationalPanel, OperationalPill, DemoDataBanner } from "../../components/common/OperationalUI";
import { DEMO_DISPUTES } from "../../data/operationsDemo";
import { DEMO_EVIDENCE_RECORDS } from "../../data/evidenceDemo";
import { analysisService } from "../../services/analysisService";
import type { A02RemittanceEvidenceAnalysis, ClaimAnalysisRecord } from "../../types/providerPreidr";
import type { DemoEvidenceRecord, DemoEvidenceStatus, EvidenceCategory, EvidenceNavigationContext } from "../../types/evidence";
import { formatDate, formatMoney, formatTimestamp } from "../../utils/format";

type SourceFilter = "All sources" | "Demo catalog" | "A02 snapshot references";
type EvidenceRow =
  | { source: "demo"; id: string; title: string; category: EvidenceCategory; claimReference: string | null; disputeId: string | null; disputeReference: string | null; createdAt: string; status: DemoEvidenceStatus; record: DemoEvidenceRecord }
  | { source: "a02"; id: string; title: string; category: EvidenceCategory; claimReference: string; disputeId: string | null; disputeReference: string | null; createdAt: string; status: string; batchId: string; adjudicationId: string; snapshot: ClaimAnalysisRecord; statusRecord: NonNullable<A02RemittanceEvidenceAnalysis["remittance_evidence_statuses"]>[number] };

const CATEGORIES: EvidenceCategory[] = ["Claim documents", "Remittance evidence", "EOB documents", "835 records", "Contract benchmarks", "Medical records", "Correspondence", "Other supporting documents"];
const STATUS_FILTERS: DemoEvidenceStatus[] = ["Received", "Pending Review", "Reviewed", "Verified", "Rejected", "Missing Information"];
const PAGE_SIZE = 8;

export function EvidenceCenterView({
  context = null,
  onBackToClaim,
  onBackToDispute,
  onBackToReadiness,
}: {
  context?: EvidenceNavigationContext | null;
  onBackToClaim?: (context: Extract<EvidenceNavigationContext, { kind: "claim" }>) => void;
  onBackToDispute?: (context: Extract<EvidenceNavigationContext, { kind: "demo-dispute" }>) => void;
  onBackToReadiness?: (context: Extract<EvidenceNavigationContext, { kind: "demo-readiness" }>) => void;
}) {
  const [demoRecords, setDemoRecords] = useState(DEMO_EVIDENCE_RECORDS);
  const [analysis, setAnalysis] = useState<ClaimAnalysisRecord | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState<unknown>(null);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<EvidenceCategory | "All evidence">("All evidence");
  const [status, setStatus] = useState<DemoEvidenceStatus | "All statuses">("All statuses");
  const [source, setSource] = useState<SourceFilter>(context?.kind === "claim" ? "A02 snapshot references" : "All sources");
  const [claimFilter, setClaimFilter] = useState(context?.kind === "claim" ? context.claimReference : context?.kind === "demo-readiness" && context.claimReference ? context.claimReference : "All claims");
  const [disputeFilter, setDisputeFilter] = useState(context?.kind === "demo-dispute" || context?.kind === "demo-readiness" ? context.demoDisputeId : "All disputes");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [sort, setSort] = useState<"newest" | "oldest" | "title">("newest");
  const [page, setPage] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [expandedMetadata, setExpandedMetadata] = useState(false);
  const [notesDraft, setNotesDraft] = useState("");
  const [noteSaved, setNoteSaved] = useState(false);
  const [associationClaim, setAssociationClaim] = useState("");
  const [associationDispute, setAssociationDispute] = useState("");

  useEffect(() => {
    if (context?.kind !== "claim") {
      setAnalysis(null);
      setAnalysisError(null);
      return;
    }
    let current = true;
    setAnalysisLoading(true);
    setAnalysisError(null);
    setAnalysis(null);
    const request = context.sourceType === "STAGED"
      ? analysisService.getLatestStagedAnalysis(context.sourceId)
      : analysisService.getLatestCanonicalAnalysis(context.sourceId);
    void request.then((record) => {
      if (current) setAnalysis(record);
    }).catch((error: unknown) => {
      if (current) setAnalysisError(error);
    }).finally(() => {
      if (current) setAnalysisLoading(false);
    });
    return () => { current = false; };
  }, [context]);

  const a02Statuses = analysis?.details.remittance_evidence_analysis?.remittance_evidence_statuses ?? [];
  const a02Rows: EvidenceRow[] = context?.kind === "claim" && analysis?.analysis_status === "COMPLETED"
    ? a02Statuses.map((item, index) => ({
      source: "a02",
      id: `A02-${item.batch_id}-${item.adjudication_id}-${index}`,
      title: "Persisted A02 remittance status reference",
      category: "Remittance evidence",
      claimReference: context.claimReference,
      disputeId: context.disputeId ?? null,
      disputeReference: context.disputeId ?? null,
      createdAt: analysis.created_at,
      status: `${item.match_status} · ${item.acceptance_status}`,
      batchId: item.batch_id,
      adjudicationId: item.adjudication_id,
      snapshot: analysis,
      statusRecord: item,
    }))
    : [];

  const rows = useMemo<EvidenceRow[]>(() => {
    const includeDemo = source !== "A02 snapshot references";
    const includeA02 = source !== "Demo catalog";
    const demoRows: EvidenceRow[] = includeDemo ? demoRecords.map((record) => ({
      source: "demo", id: record.id, title: record.title, category: record.category,
      claimReference: record.claimReference, disputeId: record.disputeId, disputeReference: record.disputeReference,
      createdAt: record.createdAt, status: record.status, record,
    })) : [];
    return [...demoRows, ...(includeA02 ? a02Rows : [])].filter((row) => {
      if (category !== "All evidence" && row.category !== category) return false;
      if (status !== "All statuses" && (row.source !== "demo" || row.status !== status)) return false;
      if (claimFilter !== "All claims" && row.claimReference !== claimFilter) return false;
      if (disputeFilter !== "All disputes" && row.disputeId !== disputeFilter) return false;
      if (dateFrom && row.createdAt.slice(0, 10) < dateFrom) return false;
      if (dateTo && row.createdAt.slice(0, 10) > dateTo) return false;
      return `${row.id} ${row.title} ${row.category} ${row.claimReference ?? ""} ${row.disputeReference ?? ""} ${row.status}`.toLowerCase().includes(search.trim().toLowerCase());
    }).sort((left, right) => sort === "title"
      ? left.title.localeCompare(right.title)
      : sort === "newest"
        ? right.createdAt.localeCompare(left.createdAt)
        : left.createdAt.localeCompare(right.createdAt));
  }, [demoRecords, a02Rows, source, category, status, claimFilter, disputeFilter, dateFrom, dateTo, search, sort]);

  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageRows = rows.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);
  const selected = pageRows.find((row) => row.id === selectedId) ?? pageRows[0] ?? null;
  const selectedDemo = selected?.source === "demo" ? demoRecords.find((record) => record.id === selected.id) ?? null : null;
  const relatedClaimReferences = Array.from(new Set(demoRecords.map((record) => record.claimReference).filter((value): value is string => Boolean(value))));
  const availableClaims = context?.kind === "claim" ? [context.claimReference, ...relatedClaimReferences.filter((value) => value !== context.claimReference)] : context?.kind === "demo-readiness" && context.claimReference ? [context.claimReference, ...relatedClaimReferences.filter((value) => value !== context.claimReference)] : relatedClaimReferences;
  const availableDisputes = context?.kind === "demo-dispute" || context?.kind === "demo-readiness" ? [context.demoDisputeId, ...DEMO_DISPUTES.map((item) => item.id).filter((id) => id !== context.demoDisputeId)] : context?.kind === "claim" && context.disputeId ? [context.disputeId, ...DEMO_DISPUTES.map((item) => item.id).filter((id) => id !== context.disputeId)] : DEMO_DISPUTES.map((item) => item.id);

  function updateSelectedDemo(updater: (record: DemoEvidenceRecord) => DemoEvidenceRecord) {
    if (!selectedDemo) return;
    setDemoRecords((current) => current.map((record) => record.id === selectedDemo.id ? updater(record) : record));
  }

  function appendActivity(action: string, detail: string, change: Partial<DemoEvidenceRecord> = {}) {
    updateSelectedDemo((record) => ({
      ...record,
      ...change,
      activity: [{ id: `${record.id}-${Date.now()}`, timestamp: new Date().toISOString(), action, actor: "Current user · local demo", detail }, ...record.activity],
    }));
  }

  function saveNote() {
    if (!notesDraft.trim()) return;
    appendActivity("Reviewer note added", notesDraft.trim(), { notes: [notesDraft.trim(), ...selectedDemo!.notes] });
    setNotesDraft("");
    setNoteSaved(true);
  }

  function setDemoStatus(nextStatus: DemoEvidenceStatus, action: string) {
    if (!selectedDemo) return;
    appendActivity(action, `Demo-only status changed to ${nextStatus}.`, { status: nextStatus });
  }

  function updateAssociation(field: "claimReference" | "disputeId", value: string) {
    const next = value || null;
    const matchingDispute = field === "claimReference"
      ? demoRecords.find((record) => record.claimReference === next)?.disputeId ?? null
      : next;
    const matchingReference = DEMO_DISPUTES.find((item) => item.id === matchingDispute)?.reference ?? null;
    appendActivity("Association updated locally", field === "claimReference" ? `Associated claim: ${next ?? "unassigned"}.` : `Associated dispute: ${matchingReference ?? "unassigned"}.`, field === "claimReference" ? { claimReference: next, disputeId: matchingDispute, disputeReference: matchingReference } : { disputeId: next, disputeReference: matchingReference });
  }

  const activeCategoryLabel = context?.kind === "claim"
    ? `Claim context · ${context.claimReference}`
    : context?.kind === "demo-dispute"
      ? `Dispute context · ${context.disputeReference}`
      : context?.kind === "demo-readiness" ? `Readiness context · ${context.disputeReference}` : "All evidence records";

  return <div className="page-enter space-y-5">
    <header className="flex flex-wrap items-end justify-between gap-4"><div><div className="eyebrow">Evidence operations</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-[#18365e]">Evidence center</h1><p className="mt-1 max-w-3xl text-sm leading-relaxed text-slate-600">Find, review, and organize evidence references across claims and disputes.</p></div>
      <div className="flex flex-wrap items-center gap-2">{context?.kind === "claim" && onBackToClaim && <button type="button" onClick={() => onBackToClaim(context)} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><ArrowLeft className="h-4 w-4"/>Return to claim</button>}{context?.kind === "demo-dispute" && onBackToDispute && <button type="button" onClick={() => onBackToDispute(context)} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><ArrowLeft className="h-4 w-4"/>Return to dispute</button>}{context?.kind === "demo-readiness" && onBackToReadiness && <button type="button" onClick={() => onBackToReadiness(context)} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><ArrowLeft className="h-4 w-4"/>Return to readiness review</button>}</div>
    </header>
    <DemoDataBanner>The document catalog, file formats, associations, and reviewer workflow are illustrative records. The only supported live evidence surface here is the read-only remittance status data available in a persisted A02 snapshot; no document file or preview API is connected.</DemoDataBanner>
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3"><span className="text-xs font-semibold text-slate-800">{activeCategoryLabel}</span><span className="inline-flex items-center gap-2 text-[11px] text-slate-500"><span className="h-2 w-2 rounded-full bg-blue-600"/>A02 snapshot references are API-backed, read-only</span></div>

    {context?.kind === "claim" && <div className="grid gap-4 xl:grid-cols-[1fr_1fr]"><ErrorBanner error={analysisError} title="Unable to load the latest A02 remittance status" onRetry={() => { setAnalysis(null); const request = context.sourceType === "STAGED" ? analysisService.getLatestStagedAnalysis(context.sourceId) : analysisService.getLatestCanonicalAnalysis(context.sourceId); setAnalysisLoading(true); void request.then(setAnalysis).catch(setAnalysisError).finally(() => setAnalysisLoading(false)); }}/><section className="surface p-4"><div className="flex flex-wrap items-start justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">A02 remittance evidence status</h2><p className="mt-1 text-xs text-slate-500">Read-only statuses from the persisted latest A02 snapshot for {context.claimReference}.</p></div>{analysis && <OperationalPill tone="blue">A02 v{analysis.analysis_version}</OperationalPill>}</div>{analysisLoading ? <LoadingState label="Loading A02 evidence status…"/> : analysis ? <p className="mt-3 text-xs text-slate-600">{a02Rows.length} remittance status reference(s) exposed by this A02 snapshot. These are metadata references, not documents.</p> : <p className="mt-3 text-xs text-slate-600">{analysisError ? "The A02 status lookup failed; details remain above." : "No persisted A02 snapshot is available for this claim. A02 is not run from Evidence Center."}</p>}</section><A02FinancialSummary analysis={analysis}/></div>}

    <div className="grid gap-5 xl:grid-cols-[minmax(330px,0.95fr)_minmax(0,1.45fr)]">
      <OperationalPanel title="Evidence library" subtitle={`${rows.length} matching record${rows.length === 1 ? "" : "s"}`} action={<span className="rounded-full bg-amber-50 px-2 py-1 text-[10px] font-semibold text-amber-900">DEMO CATALOG + A02 REFERENCES</span>}>
        <div className="space-y-3">
          <div className="relative"><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input aria-label="Search evidence" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} placeholder="Search title, claim, dispute, or reference" className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-xs focus:border-blue-600 focus:outline-none"/></div>
          <div className="grid grid-cols-2 gap-2"><label className="text-[11px] font-semibold text-slate-600">Category<select aria-label="Evidence category" value={category} onChange={(event) => { setCategory(event.target.value as EvidenceCategory | "All evidence"); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option>All evidence</option>{CATEGORIES.map((item) => <option key={item}>{item}</option>)}</select></label><label className="text-[11px] font-semibold text-slate-600">Demo status<select aria-label="Evidence status" value={status} onChange={(event) => { setStatus(event.target.value as DemoEvidenceStatus | "All statuses"); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option>All statuses</option>{STATUS_FILTERS.map((item) => <option key={item}>{item}</option>)}</select></label></div>
          <div className="grid grid-cols-2 gap-2"><label className="text-[11px] font-semibold text-slate-600">Claim<select aria-label="Claim filter" value={claimFilter} onChange={(event) => { setClaimFilter(event.target.value); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option>All claims</option>{availableClaims.map((claim) => <option key={claim}>{claim}</option>)}</select></label><label className="text-[11px] font-semibold text-slate-600">Dispute<select aria-label="Dispute filter" value={disputeFilter} onChange={(event) => { setDisputeFilter(event.target.value); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option>All disputes</option>{availableDisputes.map((id) => <option key={id} value={id}>{DEMO_DISPUTES.find((item) => item.id === id)?.reference ?? id}</option>)}</select></label></div>
          <div className="grid grid-cols-2 gap-2"><label className="text-[11px] font-semibold text-slate-600">Created from<input aria-label="Created from" type="date" value={dateFrom} onChange={(event) => { setDateFrom(event.target.value); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 px-2 py-2 text-xs"/></label><label className="text-[11px] font-semibold text-slate-600">Created to<input aria-label="Created to" type="date" value={dateTo} onChange={(event) => { setDateTo(event.target.value); setPage(0); }} className="mt-1 w-full rounded-lg border border-slate-300 px-2 py-2 text-xs"/></label></div>
          <div className="flex flex-wrap items-center justify-between gap-2"><label className="text-[11px] font-semibold text-slate-600">Source<select aria-label="Evidence source" value={source} onChange={(event) => { setSource(event.target.value as SourceFilter); setPage(0); }} className="ml-2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"><option>All sources</option><option>Demo catalog</option><option>A02 snapshot references</option></select></label><button type="button" onClick={() => setSort((current) => current === "newest" ? "oldest" : current === "oldest" ? "title" : "newest")} className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"><ArrowUpDown className="h-3.5 w-3.5"/>Sort: {sort === "title" ? "Title" : sort === "newest" ? "Newest" : "Oldest"}</button></div>
        </div>
        <div className="mt-4 overflow-hidden rounded-xl border border-slate-200">
          <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 bg-slate-50 px-3 py-2 text-[10px] font-semibold uppercase tracking-wide text-slate-500"><span>Evidence item</span><span>Status</span></div>
          <ul className="divide-y divide-slate-100">{pageRows.map((row) => <li key={row.id}><button type="button" aria-current={selected?.id === row.id ? "true" : undefined} onClick={() => { setSelectedId(row.id); setNotesDraft(""); setNoteSaved(false); setExpandedMetadata(false); }} className={`w-full px-3 py-3 text-left transition hover:bg-blue-50/60 ${selected?.id === row.id ? "bg-blue-50" : "bg-white"}`}><span className="flex items-start justify-between gap-2"><span className="min-w-0"><span className="block truncate text-xs font-semibold text-slate-900">{row.title}</span><span className="mt-1 block truncate text-[10px] text-slate-500">{row.category} · {row.id}</span></span><EvidenceStatusBadge status={row.status} demo={row.source === "demo"}/></span><span className="mt-2 flex justify-between gap-2 text-[10px] text-slate-500"><span className="truncate">{row.claimReference ?? "No claim link"}{row.disputeReference ? ` · ${row.disputeReference}` : ""}</span><span className="shrink-0">{formatDate(row.createdAt)}</span></span></button></li>)}</ul>
          {pageRows.length === 0 && <div className="p-7 text-center"><FileSearch className="mx-auto h-6 w-6 text-slate-400"/><h3 className="mt-2 text-xs font-semibold text-slate-800">No evidence matches these filters</h3><p className="mt-1 text-[11px] text-slate-500">Try another category, source, or claim association.</p><button type="button" onClick={() => { setSearch(""); setCategory("All evidence"); setStatus("All statuses"); setClaimFilter("All claims"); setDisputeFilter("All disputes"); setDateFrom(""); setDateTo(""); setSource("All sources"); setPage(0); }} className="mt-3 text-xs font-semibold text-blue-800 hover:underline">Clear filters</button></div>}
        </div>
        <div className="mt-3 flex items-center justify-between gap-3 text-[11px] text-slate-500"><span>Page {safePage + 1} of {pageCount}</span><div className="flex gap-1"><button type="button" disabled={safePage === 0} onClick={() => setPage(safePage - 1)} className="rounded-md border border-slate-300 px-2.5 py-1.5 disabled:opacity-40">Previous</button><button type="button" disabled={safePage >= pageCount - 1} onClick={() => setPage(safePage + 1)} className="rounded-md border border-slate-300 px-2.5 py-1.5 disabled:opacity-40">Next</button></div></div>
      </OperationalPanel>

      <OperationalPanel title="Evidence details" subtitle={selected ? `${selected.category} · ${selected.id}` : "Select an evidence item"}>
        {!selected ? <div className="grid min-h-64 place-items-center text-center"><div><FileCheck2 className="mx-auto h-8 w-8 text-slate-300"/><p className="mt-2 text-sm font-semibold text-slate-700">Select an item from the evidence library</p><p className="mt-1 text-xs text-slate-500">Details, metadata, and available local actions will appear here.</p></div></div>
          : selected.source === "demo" && selectedDemo ? <div className="space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3"><div className="min-w-0"><div className="eyebrow">{selectedDemo.category} · demonstration record</div><h2 className="mt-1 text-lg font-semibold text-slate-900">{selectedDemo.title}</h2><p className="mt-1 text-xs text-slate-500">{selectedDemo.id} · Source: {selectedDemo.source}</p></div><EvidenceStatusBadge status={selectedDemo.status} demo/></div>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3"><DetailValue label="Associated claim" value={selectedDemo.claimReference ?? "Unassigned"}/><DetailValue label="Associated dispute" value={selectedDemo.disputeReference ?? "Unassigned"}/><DetailValue label="Created" value={formatTimestamp(selectedDemo.createdAt)}/><DetailValue label="Illustrative file format" value={selectedDemo.illustrativeFormat}/><DetailValue label="Verification required" value={selectedDemo.verificationRequired ? "Yes · demo flag" : "Not flagged"}/><DetailValue label="File available" value="No document attached"/></div>
            <section className="rounded-xl border border-slate-200 bg-slate-50 p-4"><div className="flex items-center gap-2"><FileSearch className="h-4 w-4 text-slate-500"/><h3 className="text-xs font-semibold text-slate-800">Document preview</h3></div><div className="mt-3 grid min-h-36 place-items-center rounded-lg border border-dashed border-slate-300 bg-white px-5 text-center"><div><FileCheck2 className="mx-auto h-7 w-7 text-slate-300"/><p className="mt-2 text-xs font-semibold text-slate-700">No document is attached to this demo record</p><p className="mt-1 max-w-md text-[11px] leading-relaxed text-slate-500">The file format is illustrative metadata only. This screen does not contain document contents or a preview.</p></div></div></section>
            {selectedDemo.remittance && <section className="rounded-xl border border-blue-200 bg-blue-50/60 p-4"><div className="flex items-center justify-between gap-3"><div><h3 className="text-xs font-semibold text-blue-950">Remittance details · sample</h3><p className="mt-1 text-[10px] text-blue-800">Synthetic references; no remittance batch or EDI record is connected.</p></div><OperationalPill tone="blue">DEMO ONLY</OperationalPill></div><dl className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3"><DetailValue label="Batch reference" value={selectedDemo.remittance.batchReference}/><DetailValue label="Transaction reference" value={selectedDemo.remittance.transactionReference}/><DetailValue label="Adjudication reference" value={selectedDemo.remittance.adjudicationReference}/><DetailValue label="Reconciliation status" value={selectedDemo.remittance.reconciliationStatus}/><DetailValue label="Matching status" value={selectedDemo.remittance.matchingStatus}/></dl><div className="mt-3 grid gap-2 sm:grid-cols-3">{[["Billed", selectedDemo.remittance.billed], ["Allowed", selectedDemo.remittance.allowed], ["Paid", selectedDemo.remittance.paid]].map(([label, amount]) => <div key={String(label)} className="rounded-lg border border-blue-100 bg-white p-2.5"><div className="eyebrow">{String(label)}</div><div className="mt-1 text-xs font-semibold tabular-nums">{formatMoney(Number(amount), selectedDemo.remittance!.currency)}</div></div>)}</div></section>}
            <div className="grid gap-4 xl:grid-cols-2"><section><div className="mb-2 flex items-center justify-between"><h3 className="text-xs font-semibold text-slate-900">Document metadata</h3><button type="button" aria-expanded={expandedMetadata} onClick={() => setExpandedMetadata((current) => !current)} className="text-[11px] font-semibold text-blue-800 hover:underline">{expandedMetadata ? "Collapse" : "Expand metadata"}</button></div>{expandedMetadata && <dl className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 p-3">{Object.entries(selectedDemo.metadata).map(([key, value]) => <DetailValue key={key} label={key} value={value}/>)}</dl>}<div className="mt-4"><h3 className="text-xs font-semibold text-slate-900">Related service lines</h3>{selectedDemo.serviceLines.length ? <ul className="mt-2 space-y-1">{selectedDemo.serviceLines.map((line) => <li key={line} className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-700">{line}</li>)}</ul> : <p className="mt-2 text-xs text-slate-500">No service line association is provided.</p>}</div></section><section><h3 className="text-xs font-semibold text-slate-900">Financial relevance</h3>{selectedDemo.financialRelevance ? <div className="mt-2 rounded-xl border border-slate-200 p-3"><div className="flex items-baseline justify-between gap-2"><span className="text-xs text-slate-600">{selectedDemo.financialRelevance.label}</span><strong className="text-sm tabular-nums">{formatMoney(selectedDemo.financialRelevance.amount, selectedDemo.financialRelevance.currency)}</strong></div><p className="mt-2 text-[11px] leading-relaxed text-slate-500">{selectedDemo.financialRelevance.explanation}</p></div> : <p className="mt-2 text-xs text-slate-500">No financial relevance is recorded for this sample item.</p>}</section></div>
            <div className="grid gap-4 xl:grid-cols-2"><section><h3 className="text-xs font-semibold text-slate-900">Reviewer notes <span className="font-normal text-slate-500">· demo only</span></h3><ul className="mt-2 space-y-2">{selectedDemo.notes.map((note, index) => <li key={`${index}-${note}`} className="rounded-lg bg-slate-50 p-3 text-xs leading-relaxed text-slate-700">{note}</li>)}</ul><label htmlFor="evidence-review-note" className="mt-3 block text-[11px] font-semibold text-slate-700">Add reviewer note</label><textarea id="evidence-review-note" rows={3} value={notesDraft} onChange={(event) => { setNotesDraft(event.target.value); setNoteSaved(false); }} placeholder="Add a local review note…" className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"/><button type="button" disabled={!notesDraft.trim()} onClick={saveNote} className="mt-2 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 disabled:opacity-40">Save note locally</button>{noteSaved && <p role="status" className="mt-2 text-[11px] text-emerald-800">Note saved in this browser view only.</p>}</section><section><h3 className="text-xs font-semibold text-slate-900">Evidence review actions</h3><p className="mt-1 text-[11px] text-slate-500">All changes below are local demo state and do not record a backend verification.</p><div className="mt-3 grid gap-2 sm:grid-cols-2"><button type="button" onClick={() => setDemoStatus("Reviewed", "Marked reviewed locally")} className="inline-flex items-center justify-center gap-2 rounded-lg bg-[#18365e] px-3 py-2.5 text-xs font-semibold text-white"><Check className="h-4 w-4"/>Mark as reviewed</button><button type="button" onClick={() => appendActivity("Verification requested locally", "Reviewer flagged this demo item for verification.", { verificationRequired: true, status: "Pending Review" })} className="inline-flex items-center justify-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs font-semibold text-amber-950"><ShieldCheck className="h-4 w-4"/>Require verification</button><button type="button" onClick={() => setDemoStatus("Missing Information", "Flagged missing information")} className="inline-flex items-center justify-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs font-semibold text-rose-900"><CircleAlert className="h-4 w-4"/>Flag missing information</button><button type="button" onClick={() => setDemoStatus("Verified", "Marked verified in local demo")} className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs font-semibold text-emerald-900">Mark verified locally</button><button type="button" onClick={() => setDemoStatus("Rejected", "Marked rejected in local demo")} className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs font-semibold text-rose-900">Mark rejected locally</button><button type="button" onClick={() => appendActivity("Verification requirement cleared locally", "Demo verification flag cleared.", { verificationRequired: false })} className="rounded-lg border border-slate-300 px-3 py-2.5 text-xs font-semibold text-slate-700">Clear verification flag</button><button type="button" onClick={() => setDemoStatus("Received", "Reset sample item to received")} className="rounded-lg border border-slate-300 px-3 py-2.5 text-xs font-semibold text-slate-700">Reset to received</button></div></section></div>
            <section className="grid gap-4 xl:grid-cols-2"><div><h3 className="text-xs font-semibold text-slate-900">Associate this evidence</h3><p className="mt-1 text-[11px] text-slate-500">Changes apply to the sample record in this view only.</p><div className="mt-2 grid grid-cols-2 gap-2"><label className="text-[10px] font-semibold text-slate-600">Claim<select aria-label="Associate claim" value={associationClaim || selectedDemo.claimReference || ""} onChange={(event) => { setAssociationClaim(event.target.value); updateAssociation("claimReference", event.target.value); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option value="">Unassigned</option>{availableClaims.map((claim) => <option key={claim}>{claim}</option>)}</select></label><label className="text-[10px] font-semibold text-slate-600">Dispute<select aria-label="Associate dispute" value={associationDispute || selectedDemo.disputeId || ""} onChange={(event) => { setAssociationDispute(event.target.value); updateAssociation("disputeId", event.target.value); }} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"><option value="">Unassigned</option>{availableDisputes.map((id) => <option key={id} value={id}>{DEMO_DISPUTES.find((item) => item.id === id)?.reference ?? id}</option>)}</select></label></div></div><div><div className="flex items-center justify-between gap-2"><h3 className="text-xs font-semibold text-slate-900">Evidence history</h3><span className="text-[10px] text-slate-500">Local sample events</span></div><ol className="mt-2 space-y-2">{selectedDemo.activity.map((event) => <li key={event.id} className="rounded-lg border border-slate-100 px-3 py-2"><div className="flex flex-wrap justify-between gap-2"><span className="text-[11px] font-semibold text-slate-700">{event.action}</span><time className="text-[10px] text-slate-500">{formatTimestamp(event.timestamp)}</time></div><p className="mt-1 text-[10px] text-slate-500">{event.actor} · {event.detail}</p></li>)}</ol></div></section>
          </div>
          : selected.source === "a02" ? <A02EvidenceDetails row={selected} analysis={analysis}/> : null
        }
      </OperationalPanel>
    </div>
  </div>;
}

function A02EvidenceDetails({ row, analysis }: { row: Extract<EvidenceRow, { source: "a02" }>; analysis: ClaimAnalysisRecord | null }) {
  const status = row.statusRecord;
  const remittance = analysis?.details.remittance_evidence_analysis;
  const reported = remittance?.remittance_reported?.claim ?? [];
  return <div className="space-y-5"><div className="flex flex-wrap items-start justify-between gap-3"><div><div className="eyebrow">API-backed reference · read-only A02 snapshot</div><h2 className="mt-1 text-lg font-semibold text-slate-900">{row.title}</h2><p className="mt-1 text-xs text-slate-500">{row.snapshot.analysis_id} · version {row.snapshot.analysis_version} · {formatTimestamp(row.snapshot.created_at)}</p></div><OperationalPill tone="blue">A02 reference</OperationalPill></div><p className="rounded-lg border border-blue-100 bg-blue-50 p-3 text-xs leading-relaxed text-blue-950">This is the persisted A02 remittance evidence status reference. The frontend has no remittance batch or document retrieval service, so it cannot display the raw 835/EOB or modify its review status.</p>
    <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3"><DetailValue label="Associated claim" value={row.claimReference}/><DetailValue label="Associated dispute ID" value={row.disputeId ?? "Not linked"}/><DetailValue label="Evidence source" value="Persisted A02 analysis snapshot"/><DetailValue label="Batch reference" value={row.batchId}/><DetailValue label="Adjudication reference" value={row.adjudicationId}/><DetailValue label="Transaction reference" value="Not exposed by current frontend contract"/><DetailValue label="Match status · API" value={status.match_status}/><DetailValue label="Review status · API" value={status.review_status}/><DetailValue label="Acceptance status · API" value={status.acceptance_status}/><DetailValue label="Ingestion disposition" value={status.ingestion_disposition ?? "Not supplied"}/><DetailValue label="Validation status" value={status.validation_status ?? "Not supplied"}/></dl>
    {status.exclusion_reason && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">Exclusion reason from snapshot: {status.exclusion_reason}</p>}
    {status.validation_issues.length > 0 && <div><h3 className="text-xs font-semibold text-slate-900">Snapshot validation issues</h3><ul className="mt-2 space-y-2">{status.validation_issues.map((issue, index) => <li key={`${issue.code ?? "issue"}-${index}`} className="rounded-lg border border-slate-200 p-3 text-xs"><span className="font-semibold text-slate-800">{issue.code ?? issue.severity ?? "Issue"}</span><span className="ml-2 text-slate-600">{issue.message ?? "No message supplied."}</span></li>)}</ul></div>}
    <section><h3 className="text-xs font-semibold text-slate-900">A02 reported remittance amounts</h3>{reported.length ? <div className="mt-2 grid gap-3 sm:grid-cols-3">{reported.map((item, index) => <div key={index} className="rounded-xl border border-slate-200 p-3"><DetailAmount label="Payer paid" value={item.payer_paid_amount?.amount ?? null} currency={item.payer_paid_amount?.currency ?? null}/><DetailAmount label="Payer allowed" value={item.payer_reported_allowed_amount?.amount ?? null} currency={item.payer_reported_allowed_amount?.currency ?? null}/><DetailAmount label="Submitted charge" value={item.payer_reported_submitted_charge?.amount ?? null} currency={item.payer_reported_submitted_charge?.currency ?? null}/></div>)}</div> : <p className="mt-2 text-xs text-slate-500">The A02 snapshot does not include reported claim amount rows for this reference.</p>}</section>
    <div className="grid gap-4 xl:grid-cols-2"><section className="rounded-xl border border-slate-200 p-4"><div className="flex items-center gap-2"><FileSearch className="h-4 w-4 text-slate-500"/><h3 className="text-xs font-semibold text-slate-900">Document preview</h3></div><div className="mt-3 grid min-h-32 place-items-center rounded-lg border border-dashed border-slate-300 bg-slate-50 px-4 text-center"><p className="text-xs text-slate-600">Raw remittance document is not available from the current frontend API.</p></div></section><section className="rounded-xl border border-slate-200 p-4"><h3 className="text-xs font-semibold text-slate-900">Evidence history</h3><p className="mt-2 text-xs leading-relaxed text-slate-600">The A02 response provides current ingestion, validation, match, review, and acceptance states. A separate status history or document activity feed is not exposed by the frontend contract.</p><p className="mt-3 rounded-lg bg-slate-50 p-3 text-[11px] text-slate-500">Reviewer notes and verification actions are disabled for API-backed references until a supported write service exists.</p></section></div>
  </div>;
}

function A02FinancialSummary({ analysis }: { analysis: ClaimAnalysisRecord | null }) {
  if (!analysis) return null;
  const remittanceAnalysis = analysis.details.remittance_evidence_analysis;
  const status = analysis.remittance?.status ?? "Not reported in A02";
  return <section className="surface p-4"><div className="flex flex-wrap items-center justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">A02 reconciliation summary</h2><p className="mt-1 text-xs text-slate-500">Values read directly from the persisted analysis snapshot.</p></div><OperationalPill tone="slate">{status}</OperationalPill></div><dl className="mt-3 grid grid-cols-2 gap-3">{[["Evidence status", remittanceAnalysis?.evidence_status ?? "Not reported"], ["Snapshot version", String(analysis.analysis_version)], ["Accepted adjudications", String(remittanceAnalysis?.accepted_adjudication_ids?.length ?? 0)], ["Currency consistent", remittanceAnalysis?.currency_consistent === undefined ? "Not reported" : remittanceAnalysis.currency_consistent ? "Yes" : "No"]].map(([label, value]) => <DetailValue key={label} label={label} value={value}/>)}</dl></section>;
}

function EvidenceStatusBadge({ status, demo }: { status: string; demo: boolean }) {
  const tone = status === "Verified" || status === "Reviewed" ? "green" : status === "Missing Information" || status === "Rejected" ? "rose" : status === "Pending Review" ? "amber" : "slate";
  return <span className="inline-flex items-center gap-1"><OperationalPill tone={tone}>{status}</OperationalPill>{demo && <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[9px] font-bold text-amber-900">DEMO</span>}</span>;
}

function DetailValue({ label, value }: { label: string; value: string }) {
  return <div className="min-w-0 rounded-lg bg-slate-50 p-3"><dt className="text-[10px] font-medium text-slate-500">{label}</dt><dd className="mt-1 break-words text-xs font-semibold text-slate-800">{value}</dd></div>;
}

function DetailAmount({ label, value, currency }: { label: string; value: string | number | null; currency: string | null }) {
  return <div className="mt-2 flex justify-between gap-2 text-[11px]"><span className="text-slate-500">{label}</span><span className="font-semibold tabular-nums text-slate-800">{value === null ? "Not supplied" : currency ? formatMoney(value, currency) : `${value} · currency unavailable`}</span></div>;
}

