import {
  FileCheck2, Handshake, Info, ShieldCheck,

} from "lucide-react";
import {
  DEMO_ACTIVITY,

} from "../../data/operationsDemo";
import { IntegrationsCenterView } from "./IntegrationsCenterView";

function DemoNotice({ children = "Sample workspace  ?  actions stay in this browser and are not sent to the backend" }: { children?: string }) {
  return <div className="flex items-start gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3.5 py-3 text-xs leading-relaxed text-blue-950"><Info className="mt-0.5 h-4 w-4 shrink-0 text-blue-700" /><span><strong>Demo data.</strong> {children}</span></div>;
}

function PageTitle({ kicker, title, description, action }: { kicker: string; title: string; description: string; action?: React.ReactNode }) {
  return <div className="flex flex-wrap items-end justify-between gap-4"><div><div className="eyebrow">{kicker}</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-[#18365e]">{title}</h1><p className="mt-1 max-w-3xl text-sm leading-relaxed text-slate-600">{description}</p></div>{action}</div>;
}

function Pill({ children, tone = "slate" }: { children: React.ReactNode; tone?: "slate" | "blue" | "green" | "amber" | "rose" }) {
  const styles = { slate: "bg-slate-100 text-slate-700", blue: "bg-blue-50 text-blue-800", green: "bg-emerald-50 text-emerald-800", amber: "bg-amber-50 text-amber-900", rose: "bg-rose-50 text-rose-800" };
  return <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-[11px] font-semibold ${styles[tone]}`}>{children}</span>;
}

function Card({ title, subtitle, action, children, className = "" }: { title: string; subtitle?: string; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return <section className={`surface min-w-0 ${className}`}><header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4"><div><h2 className="text-sm font-semibold text-slate-900">{title}</h2>{subtitle && <p className="mt-1 text-xs text-slate-500">{subtitle}</p>}</div>{action}</header><div className="p-5">{children}</div></section>;
}

export { DisputeWorkspaceView as DisputeWorkspaceScreen } from "../disputes/DisputeWorkspaceView";

export { NegotiationCenterView as NegotiationCenterScreen } from "./NegotiationCenterView";

export { IdrReadinessView as IdrReadinessScreen } from "../readiness/IdrReadinessView";

export { EvidenceCenterView as EvidenceCenterScreen } from "../evidence/EvidenceCenterView";

export { DeadlineCenterView as DeadlineCenterScreen } from "./DeadlineCenterView";

export { RevenueIntelligenceView as PayerIntelligenceScreen } from "./RevenueIntelligenceView";

export function IntegrationsScreen() {
  return <IntegrationsCenterView />;
}

export function AuditActivityScreen() {
  return <div className="page-enter space-y-5"><PageTitle kicker="Governance" title="Audit activity" description="Review an example activity feed while the application audit query API is pending." /><DemoNotice>These sample events are not application audit records. Use the backend audit store for authoritative history.</DemoNotice><Card title="Recent sample activity" subtitle="Illustrative events  ?  not persisted"><ol className="divide-y divide-slate-100">{DEMO_ACTIVITY.map((event) => <li key={event.id} className="flex flex-wrap items-center gap-3 py-4"><span className="grid h-9 w-9 place-items-center rounded-full bg-blue-50 text-blue-800"><ActivityIcon type={event.type}/></span><div className="min-w-48 flex-1"><div className="text-xs font-semibold text-slate-800">{event.title}</div><div className="mt-1 text-xs text-slate-500">{event.detail}</div></div><span className="text-[11px] text-slate-500">{event.when}</span><Pill>{event.type}</Pill></li>)}</ol></Card></div>;
}

function ActivityIcon({ type }: { type: string }) {
  if (type === "Evidence") return <FileCheck2 className="h-4 w-4"/>;
  if (type === "Negotiation") return <Handshake className="h-4 w-4"/>;
  return <ShieldCheck className="h-4 w-4"/>;
}
