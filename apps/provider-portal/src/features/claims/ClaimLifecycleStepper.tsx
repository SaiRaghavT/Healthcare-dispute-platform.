import { AlertCircle, CheckCircle2, Clock, MinusCircle } from "lucide-react";
import type { ClaimLifecycleStage, LifecycleStageState } from "../../utils/businessMapping";

function stateStyles(state: LifecycleStageState): {
  card: string;
  badge: string;
  iconColor: string;
} {
  switch (state) {
    case "COMPLETED":
      return {
        card: "border-emerald-200 bg-emerald-50/40",
        badge: "bg-emerald-100 text-emerald-800",
        iconColor: "text-emerald-600",
      };
    case "ATTENTION":
      return {
        card: "border-amber-200 bg-amber-50/50",
        badge: "bg-amber-100 text-amber-800",
        iconColor: "text-amber-600",
      };
    case "BLOCKED":
      return {
        card: "border-rose-200 bg-rose-50/50",
        badge: "bg-rose-100 text-rose-800",
        iconColor: "text-rose-600",
      };
    case "PENDING":
      return {
        card: "border-sky-200 bg-sky-50/40",
        badge: "bg-sky-100 text-sky-800",
        iconColor: "text-sky-600",
      };
    case "NOT_APPLICABLE":
    default:
      return {
        card: "border-slate-200 bg-slate-50/70",
        badge: "bg-slate-200 text-slate-700",
        iconColor: "text-slate-400",
      };
  }
}

function StageIcon({
  state,
  className,
}: {
  state: LifecycleStageState;
  className: string;
}) {
  if (state === "COMPLETED") return <CheckCircle2 className={className} />;
  if (state === "ATTENTION" || state === "BLOCKED") {
    return <AlertCircle className={className} />;
  }
  if (state === "PENDING") return <Clock className={className} />;
  return <MinusCircle className={className} />;
}

export function ClaimLifecycleStepper({
  stages,
}: {
  stages: ClaimLifecycleStage[];
}) {
  return (
    <section
      aria-label="Claim Lifecycle"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-bold uppercase tracking-wide text-[#16325b]">
          Claim Lifecycle Progression
        </h2>
        <span className="text-[11px] text-slate-500">
          Reflects verified backend execution states only
        </span>
      </div>
      <ol className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-6">
        {stages.map((stage) => {
          const styles = stateStyles(stage.state);
          return (
            <li
              key={stage.key}
              className={`flex flex-col justify-between rounded-lg border p-2.5 text-xs ${styles.card}`}
            >
              <div>
                <div className="flex items-center justify-between gap-1.5">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    Step {stage.step}
                  </span>
                  <StageIcon
                    state={stage.state}
                    className={`h-3.5 w-3.5 shrink-0 ${styles.iconColor}`}
                  />
                </div>
                <div className="mt-1 font-semibold text-slate-900">
                  {stage.title}
                </div>
                <div className="mt-1.5">
                  <span
                    className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold ${styles.badge}`}
                  >
                    {stage.statusLabel}
                  </span>
                </div>
              </div>
              <p className="mt-2 text-[11px] leading-snug text-slate-600">
                {stage.detail}
              </p>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

