import { Fragment, useMemo, useState, type FormEvent } from "react";
import { Activity, AlertCircle, CheckCircle2, ChevronRight, CircleHelp, Clock3, Cloud, PlugZap, RefreshCw, Search, Settings2, ShieldCheck, X } from "lucide-react";
import { DEMO_INTEGRATIONS, DEMO_SYNC_JOBS, INTEGRATION_CATEGORIES, type IntegrationCategory, type IntegrationRecord, type IntegrationStatus, type IntegrationSyncJob } from "../../data/integrationsDemo";

const inputClass = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100";
const badgeStyle: Record<IntegrationStatus, string> = { Connected: "bg-emerald-50 text-emerald-800", Disconnected: "bg-slate-100 text-slate-700", "Attention required": "bg-amber-50 text-amber-900", "Not configured": "bg-blue-50 text-blue-800" };
const kindStyle: Record<IntegrationRecord["kind"], string> = { Product: "bg-indigo-50 text-indigo-800", Standard: "bg-violet-50 text-violet-800", Infrastructure: "bg-cyan-50 text-cyan-900", "Reference dataset": "bg-teal-50 text-teal-900" };
const statusOptions = ["All statuses", "Connected", "Disconnected", "Attention required", "Not configured"] as const;

export function IntegrationsCenterView() {
  const [records, setRecords] = useState(DEMO_INTEGRATIONS);
  const [jobs, setJobs] = useState(DEMO_SYNC_JOBS);
  const [selectedId, setSelectedId] = useState(DEMO_INTEGRATIONS[0].id);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<IntegrationCategory | "All categories">("All categories");
  const [status, setStatus] = useState<(typeof statusOptions)[number]>("All statuses");
  const [syncSearch, setSyncSearch] = useState("");
  const [toast, setToast] = useState("");
  const [configOpen, setConfigOpen] = useState(false);
  const [errorJob, setErrorJob] = useState<string | null>(null);
  const [testHistory, setTestHistory] = useState<Record<string, string>>({});
  const [draftEndpoint, setDraftEndpoint] = useState("");
  const [draftEnvironment, setDraftEnvironment] = useState("Sandbox");

  const selected = records.find((item) => item.id === selectedId) ?? records[0];
  const visible = useMemo(() => records.filter((item) => {
    const query = search.trim().toLowerCase();
    return (!query || `${item.name} ${item.description} ${item.workflow} ${item.kind}`.toLowerCase().includes(query))
      && (category === "All categories" || item.category === category)
      && (status === "All statuses" || item.status === status);
  }), [records, search, category, status]);
  const filteredJobs = useMemo(() => jobs.filter((job) => {
    const integration = records.find((item) => item.id === job.integrationId);
    const query = syncSearch.trim().toLowerCase();
    return !query || `${job.id} ${job.jobType} ${job.status} ${job.errorSummary ?? ""} ${integration?.name ?? ""}`.toLowerCase().includes(query);
  }), [jobs, records, syncSearch]);
  const counts = {
    total: records.length,
    connected: records.filter((item) => item.status === "Connected").length,
    disconnected: records.filter((item) => item.status === "Disconnected").length,
    attention: records.filter((item) => item.status === "Attention required").length,
    errors: jobs.filter((job) => job.status === "Failed").length,
  };

  function testConnection(item: IntegrationRecord) {
    const result = item.status === "Connected" ? "Demo check passed" : "Demo check requires setup";
    setTestHistory((current) => ({ ...current, [item.id]: result }));
    setToast(`${item.name}: ${result.toLowerCase()}. No external connection was made.`);
  }
  function openConfiguration(item: IntegrationRecord) {
    setDraftEndpoint(item.endpoint === "Not configured" ? "" : item.endpoint);
    setDraftEnvironment(item.environment === "Not applicable" ? "Sandbox" : item.environment);
    setConfigOpen(true);
  }
  function saveConfiguration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setRecords((current) => current.map((item) => item.id === selected.id ? { ...item, endpoint: draftEndpoint || "Not configured", environment: draftEnvironment as IntegrationRecord["environment"] } : item));
    setConfigOpen(false);
    setToast("Demo configuration saved in this page only. No credentials or external settings were stored.");
  }
  function toggleEnabled(item: IntegrationRecord) {
    setRecords((current) => current.map((row) => row.id === item.id ? { ...row, enabled: !row.enabled } : row));
    setToast(`${item.name} ${item.enabled ? "disabled" : "enabled"} in this local demo view.`);
  }
  function retryJob(job: IntegrationSyncJob) {
    setJobs((current) => current.map((item) => item.id === job.id ? { ...item, status: "Retry queued", completed: "Awaiting demo retry", errorSummary: null } : item));
    setToast(`${job.id} retry queued in the demo. No job was sent to a service.`);
  }

  return <div className="page-enter space-y-5">
    <header className="flex flex-wrap items-end justify-between gap-4"><div><div className="eyebrow">Platform connections</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-[#18365e]">Integrations Center</h1><p className="mt-1 max-w-3xl text-sm text-slate-600">Review the systems, transaction standards, reference sources, and infrastructure around Provider Pre-IDR.</p></div><span className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-semibold text-blue-900"><Activity className="h-4 w-4"/> Demonstration data · actions are simulated</span></header>

    <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-950"><strong>Demo workspace.</strong> Status, response times, synchronization history, and errors below are illustrative. This screen does not connect to external systems, persist configuration, or store credentials.</div>

    <section aria-label="Integration overview" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <Metric icon={<PlugZap/>} label="Total integrations" value={counts.total} tone="blue"/>
      <Metric icon={<CheckCircle2/>} label="Connected" value={counts.connected} tone="green"/>
      <Metric icon={<Cloud/>} label="Disconnected" value={counts.disconnected} tone="slate"/>
      <Metric icon={<AlertCircle/>} label="Attention required" value={counts.attention} tone="amber"/>
    </section>

    {toast && <div role="status" className="flex items-center justify-between gap-3 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-950"><span>{toast}</span><button aria-label="Dismiss notification" onClick={() => setToast("")}><X className="h-4 w-4"/></button></div>}

    <section className="grid items-start gap-5 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
      <div className="surface min-w-0">
        <div className="border-b border-slate-100 px-5 py-4"><div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="text-sm font-semibold text-slate-900">Integration directory</h2><p className="mt-1 text-xs text-slate-500">Products, standards, datasets, and infrastructure are labeled by type.</p></div><span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-600">{visible.length} shown</span></div>
          <div className="mt-4 grid gap-2 sm:grid-cols-3"><label className="relative sm:col-span-1"><span className="sr-only">Search integrations</span><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input aria-label="Search integrations" className={`${inputClass} pl-9`} placeholder="Search integrations" value={search} onChange={(event) => setSearch(event.target.value)}/></label><label><span className="sr-only">Filter category</span><select aria-label="Filter category" className={inputClass} value={category} onChange={(event) => setCategory(event.target.value as typeof category)}><option>All categories</option>{INTEGRATION_CATEGORIES.map((item) => <option key={item}>{item}</option>)}</select></label><label><span className="sr-only">Filter status</span><select aria-label="Filter status" className={inputClass} value={status} onChange={(event) => setStatus(event.target.value as typeof status)}>{statusOptions.map((item) => <option key={item}>{item}</option>)}</select></label></div>
        </div>
        <div className="divide-y divide-slate-100">
          {visible.map((item) => <button type="button" key={item.id} onClick={() => setSelectedId(item.id)} aria-pressed={selectedId === item.id} className={`block w-full min-w-0 p-4 text-left transition hover:bg-slate-50 ${selectedId === item.id ? "bg-blue-50/70 ring-1 ring-inset ring-blue-200" : ""}`}>
            <div className="flex items-start justify-between gap-3"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><span className="font-semibold text-slate-900">{item.name}</span><Badge className={kindStyle[item.kind]}>{item.kind}</Badge></div><div className="mt-1 flex flex-wrap gap-x-2 text-[11px] text-slate-500"><span>{item.category}</span><span>·</span><span>{item.environment}</span></div></div><Badge className={badgeStyle[item.status]}>{item.status}</Badge></div>
            <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-slate-600">{item.description}</p><div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500"><span>Workflow: {item.workflow}</span><span>Last sync: {item.lastSync}</span></div>
          </button>)}
          {visible.length === 0 && <div className="p-8 text-center"><CircleHelp className="mx-auto h-6 w-6 text-slate-400"/><p className="mt-2 text-sm font-medium text-slate-700">No integrations match these filters</p><button className="mt-2 text-xs font-semibold text-blue-700" onClick={() => { setSearch(""); setCategory("All categories"); setStatus("All statuses"); }}>Clear filters</button></div>}
        </div>
      </div>

      {selected && <section aria-label="Integration detail" className="surface min-w-0 overflow-hidden">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4"><div><div className="eyebrow">Integration detail</div><h2 className="mt-1 text-lg font-semibold text-slate-900">{selected.name}</h2><div className="mt-2 flex flex-wrap gap-2"><Badge className={kindStyle[selected.kind]}>{selected.kind}</Badge><Badge className={badgeStyle[selected.status]}>{selected.status}</Badge></div></div><button type="button" aria-pressed={selected.enabled} onClick={() => toggleEnabled(selected)} className={`rounded-full px-3 py-1.5 text-xs font-semibold ${selected.enabled ? "bg-emerald-100 text-emerald-900" : "bg-slate-100 text-slate-700"}`}>{selected.enabled ? "Enabled · click to disable" : "Disabled · click to enable"}</button></div>
        <div className="space-y-5 p-5">
          <p className="text-sm leading-relaxed text-slate-600">{selected.description}</p>
          <div className="grid gap-3 sm:grid-cols-2"><Detail label="Category" value={selected.category}/><Detail label="Environment" value={selected.environment}/><Detail label="Related workflow" value={selected.workflow}/><Detail label="Last synchronization" value={selected.lastSync}/><Detail label="Authentication" value={selected.authMethod}/><Detail label="Endpoint / base URL" value={selected.endpoint} mono/></div>
          <div><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Supported resources / scope</h3><div className="mt-2 flex flex-wrap gap-2">{selected.resources.map((resource) => <span key={resource} className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-700">{resource}</span>)}</div><p className="mt-2 text-[11px] leading-relaxed text-slate-500">A listed standard or product does not imply a direct API or configured trading partner connection.</p></div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4"><div className="flex items-center justify-between gap-3"><div><h3 className="text-sm font-semibold text-slate-900">API health monitor</h3><p className="mt-1 text-[11px] text-slate-500">Illustrative sample metrics · not live monitoring</p></div><Activity className="h-4 w-4 text-slate-400"/></div><div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4"><Mini label="Availability" value={selected.responseMs === null ? "Not checked" : selected.status === "Connected" ? "Available · demo" : "Unavailable · demo"}/><Mini label="Response time" value={selected.responseMs === null ? "—" : `${selected.responseMs} ms`}/><Mini label="Last health check" value={selected.lastHealthCheck}/><Mini label="Error count" value={String(selected.errorCount)}/></div></div>
          <div className="flex flex-wrap gap-2"><button onClick={() => testConnection(selected)} className="inline-flex items-center gap-2 rounded-lg bg-blue-700 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-800"><PlugZap className="h-4 w-4"/>Test connection (demo)</button><button onClick={() => openConfiguration(selected)} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><Settings2 className="h-4 w-4"/>Configure</button><button onClick={() => document.getElementById("sync-history")?.scrollIntoView({ behavior: "smooth", block: "start" })} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><Clock3 className="h-4 w-4"/>View sync history</button></div>
          {testHistory[selected.id] && <p role="status" className="text-xs text-slate-600">Most recent demo test: {testHistory[selected.id]}. No external system was contacted.</p>}
          <HistoryForIntegration jobs={jobs} integration={selected} errorJob={errorJob} setErrorJob={setErrorJob} onRetry={retryJob}/>
        </div>
      </section>}
    </section>

    <section className="grid gap-5 lg:grid-cols-2" aria-label="Recent integration activity">
      <div className="surface p-5"><div className="flex items-center justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">Recent synchronization jobs</h2><p className="mt-1 text-xs text-slate-500">Latest sample activity · demonstration records</p></div><button onClick={() => document.getElementById("sync-history")?.scrollIntoView({ behavior: "smooth" })} className="text-xs font-semibold text-blue-700">Full history <ChevronRight className="inline h-3.5 w-3.5"/></button></div><ul className="mt-3 divide-y divide-slate-100">{jobs.slice(0, 3).map((job) => <li key={job.id} className="flex flex-wrap items-center justify-between gap-2 py-3"><div><div className="text-xs font-semibold text-slate-800">{job.id} · {job.jobType}</div><div className="mt-1 text-[11px] text-slate-500">{records.find((item) => item.id === job.integrationId)?.name} · {job.started}</div></div><JobBadge status={job.status}/></li>)}</ul></div>
      <div className="surface p-5"><div className="flex items-center justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">Recent integration errors</h2><p className="mt-1 text-xs text-slate-500">{counts.errors} failed sample jobs · not live alerts</p></div><AlertCircle className="h-4 w-4 text-amber-700"/></div><ul className="mt-3 divide-y divide-slate-100">{jobs.filter((job) => job.status === "Failed").slice(0, 3).map((job) => <li key={job.id} className="flex flex-wrap items-start justify-between gap-2 py-3"><div className="min-w-0"><div className="text-xs font-semibold text-rose-800">{records.find((item) => item.id === job.integrationId)?.name}</div><p className="mt-1 text-xs text-slate-600">{job.errorSummary}</p></div><button onClick={() => { setErrorJob(job.id); document.getElementById("sync-history")?.scrollIntoView({ behavior: "smooth" }); }} className="whitespace-nowrap text-[11px] font-semibold text-blue-700">View details</button></li>)}</ul></div>
    </section>

    <section className="surface min-w-0" aria-label="Synchronization history" id="sync-history">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-slate-100 px-5 py-4"><div><h2 className="text-sm font-semibold text-slate-900">Synchronization history</h2><p className="mt-1 text-xs text-slate-500">Recent sample jobs and demonstration errors · no live job queue is connected.</p></div><label className="relative w-full sm:max-w-xs"><span className="sr-only">Search sync history</span><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input aria-label="Search sync history" className={`${inputClass} pl-9`} placeholder="Search jobs, integrations, errors" value={syncSearch} onChange={(event) => setSyncSearch(event.target.value)}/></label></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[880px] text-left text-xs"><thead className="bg-slate-50 text-[10px] uppercase tracking-wide text-slate-500"><tr>{["Job reference", "Integration", "Job type", "Started", "Completed", "Records", "Status", "Error summary", "Action"].map((heading) => <th key={heading} className="px-3 py-3 font-semibold">{heading}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{filteredJobs.map((job) => { const integration = records.find((item) => item.id === job.integrationId); return <Fragment key={job.id}><tr className="align-top"><td className="whitespace-nowrap px-3 py-3 font-mono font-semibold text-slate-700">{job.id}</td><td className="px-3 py-3">{integration?.name}</td><td className="px-3 py-3">{job.jobType}</td><td className="whitespace-nowrap px-3 py-3 text-slate-500">{job.started}</td><td className="whitespace-nowrap px-3 py-3 text-slate-500">{job.completed}</td><td className="px-3 py-3">{job.records}</td><td className="px-3 py-3"><JobBadge status={job.status}/></td><td className="max-w-[220px] px-3 py-3 text-slate-600">{job.errorSummary ?? "—"}</td><td className="px-3 py-3"><div className="flex gap-2">{job.status === "Failed" && <button className="whitespace-nowrap font-semibold text-blue-700 hover:underline" onClick={() => retryJob(job)}>Retry demo</button>}{job.errorDetails && <button className="whitespace-nowrap font-semibold text-slate-700 hover:underline" onClick={() => setErrorJob(errorJob === job.id ? null : job.id)}>{errorJob === job.id ? "Hide error" : "Error details"}</button>}</div></td></tr>{errorJob === job.id && job.errorDetails && <tr><td colSpan={9} className="bg-rose-50 px-4 py-3 text-xs leading-relaxed text-rose-900"><strong>Error details for {job.id}:</strong> {job.errorDetails}</td></tr>}</Fragment>; })}</tbody></table></div>
      {filteredJobs.length === 0 && <p className="p-8 text-center text-sm text-slate-500">No synchronization jobs match this search.</p>}
      <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 px-5 py-3 text-xs text-slate-500"><RefreshCw className="h-3.5 w-3.5"/>Recent synchronization jobs: {jobs.length} sample records · Recent integration errors: {counts.errors} failed sample jobs.</div>
    </section>

    {configOpen && selected && <div role="dialog" aria-modal="true" aria-labelledby="config-title" className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"><form onSubmit={saveConfiguration} className="w-full max-w-lg rounded-xl bg-white shadow-xl"><div className="flex items-center justify-between border-b border-slate-100 px-5 py-4"><div><h2 id="config-title" className="font-semibold text-slate-900">Configure {selected.name}</h2><p className="mt-1 text-xs text-slate-500">Demo form only. Changes remain in this page state.</p></div><button type="button" aria-label="Close configuration" onClick={() => setConfigOpen(false)}><X className="h-4 w-4"/></button></div><div className="space-y-4 p-5"><label className="block text-xs font-semibold text-slate-700">Endpoint / base URL<input className={`${inputClass} mt-1`} value={draftEndpoint} onChange={(event) => setDraftEndpoint(event.target.value)} placeholder="Enter a non-secret endpoint"/></label><label className="block text-xs font-semibold text-slate-700">Environment<select className={`${inputClass} mt-1`} value={draftEnvironment} onChange={(event) => setDraftEnvironment(event.target.value)}><option>Sandbox</option><option>Production</option></select></label><div className="rounded-lg bg-amber-50 p-3 text-xs leading-relaxed text-amber-950"><ShieldCheck className="mr-1 inline h-4 w-4"/>Do not enter passwords, API keys, tokens, or other secrets. This prototype does not store credentials.</div></div><div className="flex justify-end gap-2 border-t border-slate-100 bg-slate-50 px-5 py-3"><button type="button" onClick={() => setConfigOpen(false)} className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700">Cancel</button><button type="submit" className="rounded-lg bg-blue-700 px-3 py-2 text-xs font-semibold text-white">Save demo configuration</button></div></form></div>}
  </div>;
}

function Metric({ icon, label, value, tone }: { icon: React.ReactNode; label: string; value: number; tone: "blue" | "green" | "slate" | "amber" }) {
  const styles = { blue: "bg-blue-50 text-blue-800", green: "bg-emerald-50 text-emerald-800", slate: "bg-slate-100 text-slate-700", amber: "bg-amber-50 text-amber-900" };
  return <div className="surface flex items-center gap-3 p-4"><span className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl ${styles[tone]}`}>{icon}</span><div><div className="text-xs text-slate-500">{label}</div><div className="mt-0.5 text-xl font-semibold text-slate-900">{value}</div></div></div>;
}
function Badge({ children, className }: { children: React.ReactNode; className: string }) { return <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-[10px] font-semibold ${className}`}>{children}</span>; }
function Detail({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) { return <div className="min-w-0 rounded-lg border border-slate-100 bg-white p-3"><div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">{label}</div><div className={`mt-1 break-words text-xs text-slate-800 ${mono ? "font-mono" : ""}`}>{value}</div></div>; }
function Mini({ label, value }: { label: string; value: string }) { return <div className="min-w-0"><div className="text-[10px] text-slate-500">{label}</div><div className="mt-1 break-words text-xs font-semibold text-slate-800">{value}</div></div>; }
function JobBadge({ status }: { status: IntegrationSyncJob["status"] }) { const cls = status === "Succeeded" ? "bg-emerald-50 text-emerald-800" : status === "Failed" ? "bg-rose-50 text-rose-800" : status === "Running" ? "bg-blue-50 text-blue-800" : "bg-amber-50 text-amber-900"; return <span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${cls}`}>{status}</span>; }
function HistoryForIntegration({ jobs, integration, errorJob, setErrorJob, onRetry }: { jobs: IntegrationSyncJob[]; integration: IntegrationRecord; errorJob: string | null; setErrorJob: (id: string | null) => void; onRetry: (job: IntegrationSyncJob) => void }) {
  const related = jobs.filter((job) => job.integrationId === integration.id);
  return <div><div className="mb-2 flex items-center justify-between"><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Connection and error history</h3><span className="text-[10px] text-slate-400">{related.length} sample jobs</span></div>{related.length ? <div className="space-y-2">{related.map((job) => <div key={job.id} className="rounded-lg border border-slate-200 p-3"><div className="flex flex-wrap items-center justify-between gap-2"><div><span className="font-mono text-xs font-semibold text-slate-700">{job.id}</span><span className="ml-2 text-xs text-slate-500">{job.jobType}</span></div><JobBadge status={job.status}/></div>{job.errorSummary && <p className="mt-2 text-xs text-rose-800">{job.errorSummary}</p>}{errorJob === job.id && job.errorDetails && <p className="mt-2 rounded bg-rose-50 p-2 text-xs leading-relaxed text-rose-900">{job.errorDetails}</p>}<div className="mt-2 flex gap-3">{job.errorDetails && <button onClick={() => setErrorJob(errorJob === job.id ? null : job.id)} className="text-[11px] font-semibold text-blue-700">{errorJob === job.id ? "Hide error details" : "View error details"}</button>}{job.status === "Failed" && <button onClick={() => onRetry(job)} className="text-[11px] font-semibold text-blue-700">Retry demo job</button>}</div></div>)}</div> : <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500">No sample connection or sync jobs are available for this integration.</p>}</div>;
}
