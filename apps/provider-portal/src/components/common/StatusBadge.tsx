import type { ReactNode } from "react";
import { getBusinessStatusMeta, type BadgeTone } from "../../utils/businessMapping";

const TONE_CLASSES: Record<BadgeTone, string> = {
  emerald: "bg-emerald-50 text-emerald-800 ring-emerald-600/20",
  amber: "bg-amber-50 text-amber-800 ring-amber-600/20",
  rose: "bg-rose-50 text-rose-800 ring-rose-600/20",
  sky: "bg-sky-50 text-sky-800 ring-sky-600/20",
  indigo: "bg-blue-50 text-blue-900 ring-blue-700/20",
  slate: "bg-slate-100 text-slate-700 ring-slate-500/20",
};

export function StatusBadge({
  value,
  tone,
  rawLabel = false,
  children,
}: {
  value: string | null | undefined;
  tone?: BadgeTone;
  rawLabel?: boolean;
  children?: ReactNode;
}) {
  const meta = getBusinessStatusMeta(value);
  const resolvedTone = tone ?? meta.tone;
  const label = children ?? (rawLabel && value ? value : meta.label);

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE_CLASSES[resolvedTone]}`}
    >
      {label}
    </span>
  );
}

