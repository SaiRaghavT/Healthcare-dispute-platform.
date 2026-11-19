import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Hand,
  Loader2,
  XCircle,
} from "lucide-react";

export type WorkflowNodeState =
  | "Pending"
  | "In Progress"
  | "Completed"
  | "Warning"
  | "Failed"
  | "Requires User Action";

export interface WorkflowNodeSpec {
  id: string;
  label: string;
  caption: string;
  state: WorkflowNodeState;
}

const STATE_CONFIG: Record<
  WorkflowNodeState,
  {
    cardClass: string;
    badgeClass: string;
    Icon: typeof Clock;
  }
> = {
  Pending: {
    cardClass: "border-slate-200 bg-slate-50/70 text-slate-700",
    badgeClass: "bg-slate-200 text-slate-700",
    Icon: Clock,
  },
  "In Progress": {
    cardClass: "border-sky-300 bg-sky-50 text-sky-900",
    badgeClass: "bg-sky-600 text-white",
    Icon: Loader2,
  },
  Completed: {
    cardClass: "border-emerald-200 bg-emerald-50/80 text-emerald-950",
    badgeClass: "bg-emerald-600 text-white",
    Icon: CheckCircle2,
  },
  Warning: {
    cardClass: "border-amber-300 bg-amber-50 text-amber-950",
    badgeClass: "bg-amber-600 text-white",
    Icon: AlertTriangle,
  },
  Failed: {
    cardClass: "border-rose-300 bg-rose-50 text-rose-950",
    badgeClass: "bg-rose-600 text-white",
    Icon: XCircle,
  },
  "Requires User Action": {
    cardClass: "border-[#1e4d8c] bg-blue-50/80 text-[#16325b] ring-1 ring-[#1e4d8c]/20",
    badgeClass: "bg-[#1e4d8c] text-white",
    Icon: Hand,
  },
};

export function AgentWorkflowDiagram({
  title,
  subtitle,
  nodes,
}: {
  title: string;
  subtitle: string;
  nodes: WorkflowNodeSpec[];
}) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
          <p className="text-xs text-slate-500">{subtitle}</p>
        </div>
      </div>

      <div className="flex flex-wrap items-stretch gap-2">
        {nodes.map((node, index) => {
          const cfg = STATE_CONFIG[node.state];
          const Icon = cfg.Icon;
          return (
            <div key={node.id} className="flex items-center gap-2">
              <div
                className={`flex min-w-36 max-w-44 flex-col justify-between rounded-lg border p-3 ${cfg.cardClass}`}
              >
                <div className="flex items-start justify-between gap-1.5">
                  <span className="text-xs font-semibold leading-snug">
                    {node.label}
                  </span>
                  <Icon
                    className={`h-3.5 w-3.5 shrink-0 ${
                      node.state === "In Progress" ? "animate-spin" : ""
                    }`}
                  />
                </div>
                <p className="mt-1.5 text-[11px] opacity-85">{node.caption}</p>
                <span
                  className={`mt-2 inline-block w-fit rounded-full px-2 py-0.5 text-[10px] font-semibold ${cfg.badgeClass}`}
                >
                  {node.state}
                </span>
              </div>
              {index < nodes.length - 1 && (
                <ArrowRight className="h-4 w-4 shrink-0 text-slate-400" />
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

