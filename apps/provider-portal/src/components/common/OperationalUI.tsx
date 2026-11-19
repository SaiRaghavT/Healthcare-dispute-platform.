import type { ReactNode } from "react";
import { Info } from "lucide-react";
import type { DemoTimelineEvent } from "../../data/disputeWorkspaceDemo";

type PillTone = "slate" | "blue" | "green" | "amber" | "rose";

export function DemoDataBanner({ children }: { children: ReactNode }) {
  return <div className="flex items-start gap-2 rounded-xl border border-blue-200 bg-blue-50 px-3.5 py-3 text-xs leading-relaxed text-blue-950"><Info className="mt-0.5 h-4 w-4 shrink-0 text-blue-700"/><span><strong>Demo data.</strong> {children}</span></div>;
}

export function OperationalPanel({ title, subtitle, action, children, className = "" }: { title: string; subtitle?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`surface min-w-0 ${className}`}><header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4"><div className="min-w-0"><h2 className="break-words text-sm font-semibold text-slate-900">{title}</h2>{subtitle && <p className="mt-1 break-words text-xs text-slate-500">{subtitle}</p>}</div>{action}</header><div className="p-5">{children}</div></section>;
}

export function OperationalPill({ children, tone = "slate" }: { children: ReactNode; tone?: PillTone }) {
  const styles: Record<PillTone, string> = { slate: "bg-slate-100 text-slate-700", blue: "bg-blue-50 text-blue-800", green: "bg-emerald-50 text-emerald-800", amber: "bg-amber-50 text-amber-900", rose: "bg-rose-50 text-rose-800" };
  return <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-[11px] font-semibold ${styles[tone]}`}>{children}</span>;
}

export function OperationalTimeline({ events }: { events: DemoTimelineEvent[] }) {
  if (events.length === 0) return <p className="rounded-lg border border-dashed border-slate-300 p-5 text-center text-xs text-slate-500">No events are recorded in this demonstration.</p>;
  return <ol className="space-y-0">{events.map((event) => <li key={event.id} className="relative flex gap-3 pb-5 last:pb-0"><span className="relative mt-1 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-blue-50"><span className="h-2 w-2 rounded-full bg-blue-700"/></span><span aria-hidden="true" className="absolute bottom-0 left-[13px] top-8 w-px bg-slate-200"/><div className="min-w-0 flex-1"><div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1"><h3 className="text-xs font-semibold text-slate-800">{event.title}</h3><time className="text-[10px] text-slate-500">{event.date}</time></div><p className="mt-1 text-xs leading-relaxed text-slate-600">{event.detail}</p><p className="mt-1 text-[10px] text-slate-400">{event.actor} · {event.kind}</p></div></li>)}</ol>;
}
