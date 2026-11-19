import { Loader2 } from "lucide-react";

export function LoadingState({ label = "Loading data..." }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-10 text-sm text-slate-600">
      <Loader2 className="h-4 w-4 animate-spin text-[#1e3a5f]" />
      <span>{label}</span>
    </div>
  );
}

