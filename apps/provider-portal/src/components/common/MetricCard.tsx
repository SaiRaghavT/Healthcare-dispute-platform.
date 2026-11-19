export function MetricCard({
  label,
  value,
  hint,
  accent = "default",
  unavailable = false,
}: {
  label: string;
  value: string | number;
  hint?: string;
  accent?: "default" | "navy" | "emerald" | "amber" | "rose";
  unavailable?: boolean;
}) {
  const accentRing =
    accent === "emerald"
      ? "border-l-4 border-l-emerald-600"
      : accent === "amber"
        ? "border-l-4 border-l-amber-500"
        : accent === "rose"
          ? "border-l-4 border-l-rose-600"
          : accent === "navy"
            ? "border-l-4 border-l-[#1e3a5f]"
            : "";

  return (
    <div
      className={`rounded-xl border border-slate-200 bg-white p-4 shadow-xs ${accentRing} ${
        unavailable ? "bg-slate-50/80" : ""
      }`}
    >
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div
        className={`mt-1.5 font-semibold ${
          unavailable ? "text-sm text-slate-600" : "text-2xl text-slate-900"
        }`}
      >
        {value}
      </div>
      {hint && <div className="mt-1 text-[11px] text-slate-500">{hint}</div>}
    </div>
  );
}

