import { useState } from "react";
import { ArrowRight, Check, ShieldCheck } from "lucide-react";
import type { AuthUser } from "../../auth/authState";
import type { AppSettings, NavSection } from "../../types/ui";

type SettingsTab = "Profile" | "Organization" | "Preferences" | "Notifications" | "Security" | "Permissions";

export function SettingsView({
  settings, onUpdateSettings, backendHealthy, onRecheckHealth, user, onNavigate,
}: {
  settings: AppSettings;
  onUpdateSettings: (next: AppSettings) => void;
  backendHealthy: boolean | null;
  onRecheckHealth: () => void;
  user: AuthUser;
  onNavigate: (section: NavSection) => void;
}) {
  const [tab, setTab] = useState<SettingsTab>("Preferences");
  const tabs: SettingsTab[] = ["Profile", "Organization", "Preferences", "Notifications", "Security", "Permissions"];
  return <div className="page-enter space-y-5">
    <div><div className="eyebrow">Workspace administration</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-[#18365e]">Settings</h1><p className="mt-1 text-sm text-slate-600">Review your current session and manage browser-local display preferences.</p></div>
    <div className="grid gap-5 xl:grid-cols-[220px_minmax(0,1fr)]"><nav aria-label="Settings sections" className="surface h-fit p-2">{tabs.map((item) => <button key={item} aria-current={tab === item ? "page" : undefined} onClick={() => setTab(item)} className={`block w-full rounded-lg px-3 py-2.5 text-left text-xs font-semibold ${tab === item ? "bg-blue-50 text-blue-900" : "text-slate-600 hover:bg-slate-50"}`}>{item}</button>)}<div className="my-2 border-t border-slate-100"/><button onClick={() => onNavigate("integrations")} className="block w-full rounded-lg px-3 py-2.5 text-left text-xs font-semibold text-slate-600 hover:bg-slate-50">Integrations</button><button onClick={() => onNavigate("audit")} className="flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-xs font-semibold text-slate-600 hover:bg-slate-50">Audit activity<ArrowRight className="h-3.5 w-3.5"/></button></nav>
      <section className="surface min-h-[430px] p-5 sm:p-7"><div className="border-b border-slate-100 pb-4"><h2 className="text-base font-semibold text-slate-900">{tab}</h2><p className="mt-1 text-xs text-slate-500">{tab === "Preferences" ? "These settings apply in this browser session only." : "Read-only information from the active application session."}</p></div>
        {tab === "Profile" && <div className="mt-5 grid gap-4 sm:grid-cols-2">{[["Display name", user.display_name], ["Email", user.email], ["Account roles", user.roles.join(", ") || "No roles returned"]].map(([name, value]) => <div key={name} className="rounded-xl bg-slate-50 p-4"><div className="eyebrow">{name}</div><div className="mt-2 break-words text-sm font-semibold text-slate-800">{value}</div></div>)}</div>}
        {tab === "Organization" && <div className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs leading-relaxed text-amber-950"><strong>Organization profile is not available.</strong><p className="mt-1">The current session response does not provide organization details or an organization settings API.</p></div>}
        {tab === "Preferences" && <div className="mt-4 divide-y divide-slate-100">{[
          { key: "maskSensitiveRefs", title: "Mask patient and organization references", detail: "Hides or abbreviates identifiers in supported operational tables.", checked: settings.maskSensitiveRefs, update: (value: boolean) => onUpdateSettings({ ...settings, maskSensitiveRefs: value }) },
          { key: "confirmBeforeAnalysis", title: "Confirm before running A02", detail: "Shows a confirmation before creating or retrieving an analysis snapshot.", checked: settings.confirmBeforeAnalysis, update: (value: boolean) => onUpdateSettings({ ...settings, confirmBeforeAnalysis: value }) },
          { key: "developerMode", title: "Technical diagnostics in analysis results", detail: "Shows additional technical fields in the existing analysis views.", checked: settings.developerMode, update: (value: boolean) => onUpdateSettings({ ...settings, developerMode: value }) },
        ].map((pref) => <label key={pref.key} className="flex items-start justify-between gap-5 py-4"><span><span className="block text-sm font-semibold text-slate-800">{pref.title}</span><span className="mt-1 block max-w-2xl text-xs leading-relaxed text-slate-500">{pref.detail}</span></span><input aria-label={pref.title} type="checkbox" checked={pref.checked} onChange={(e) => pref.update(e.target.checked)} className="mt-1 h-4 w-4 accent-[#245b96]"/></label>)}<div className="flex flex-wrap items-center justify-between gap-4 py-4"><span><span className="block text-sm font-semibold text-slate-800">Default table page size</span><span className="mt-1 block text-xs text-slate-500">Used by claims, disputes and history views.</span></span><select aria-label="Default table page size" value={settings.defaultPageSize} onChange={(e) => onUpdateSettings({ ...settings, defaultPageSize: Number(e.target.value) })} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs"><option value={10}>10 rows</option><option value={25}>25 rows</option><option value={50}>50 rows</option></select></div><div className="mt-2 flex items-start gap-2 rounded-lg bg-blue-50 p-3 text-[11px] leading-relaxed text-blue-900"><InfoIcon/><span>Preferences are held in application memory and reset when the page reloads. They are not written to a server or saved to your account.</span></div></div>}
        {tab === "Security" && <div className="mt-5 space-y-4"><div className="flex items-start gap-3 rounded-xl bg-emerald-50 p-4 text-xs text-emerald-900"><ShieldCheck className="h-5 w-5 shrink-0"/><div><strong>Authenticated session</strong><p className="mt-1">The portal session is provided by the application auth service. This page cannot update credentials or session policy.</p></div></div><div className="rounded-xl border border-slate-200 p-4"><div className="text-sm font-semibold">API connectivity</div><div className="mt-1 text-xs text-slate-500">Health endpoint status: {backendHealthy === true ? "Online" : backendHealthy === false ? "Unavailable" : "Checking"}</div><button onClick={onRecheckHealth} className="mt-3 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold hover:bg-slate-50">Check connection</button></div></div>}
        {tab === "Notifications" && <div className="mt-5 rounded-xl border border-blue-100 bg-blue-50 p-4 text-xs leading-relaxed text-blue-950"><strong>Session notifications</strong><p className="mt-1">This workspace shows in-session notices for actions such as completed claim analysis. There is no notification delivery preference or email integration configured here, and notices are cleared when the session ends.</p></div>}
        {tab === "Permissions" && <div className="mt-5"><p className="text-xs text-slate-500">Permissions reported for the signed-in user. The backend remains authoritative for access checks.</p><div className="mt-4 flex flex-wrap gap-2">{user.permissions.length ? user.permissions.map((permission) => <span key={permission} className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono text-[10px] text-slate-700">{permission}</span>) : <span className="text-xs text-slate-500">No permissions returned by the session API.</span>}</div></div>}
      </section>
    </div>
  </div>;
}

function InfoIcon() { return <Check className="mt-0.5 h-4 w-4 shrink-0"/>; }
