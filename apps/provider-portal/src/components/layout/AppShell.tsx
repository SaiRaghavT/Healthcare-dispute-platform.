import { useState, type ReactNode } from "react";
import { Bell, ChevronDown, ChevronLeft, ChevronRight, LogOut, Menu, Search, Shield, UserCircle2, X } from "lucide-react";
import { NAV_GROUPS, SECTION_TITLES } from "./NavConfig";
import type { AppNotification, NavSection } from "../../types/ui";
import type { AuthUser } from "../../auth/authState";

export function AppShell({
  activeSection, onNavigate, backendHealthy, globalSearch, onGlobalSearchSubmit,
  notifications, onClearNotifications, user, onLogout, children,
}: {
  activeSection: NavSection;
  onNavigate: (section: NavSection) => void;
  backendHealthy: boolean | null;
  globalSearch: string;
  onGlobalSearchSubmit: (query: string) => void;
  notifications: AppNotification[];
  onClearNotifications: () => void;
  user: AuthUser;
  onLogout: () => void;
  children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ claims: true, disputes: true, evidence: true });
  const [search, setSearch] = useState(globalSearch);
  const [menu, setMenu] = useState<"notifications" | "profile" | null>(null);

  function navigate(section: NavSection) {
    onNavigate(section);
    setMobileOpen(false);
  }

  return <div className="min-h-screen bg-[var(--color-canvas)] text-[var(--color-ink)]">
    <header className={`sticky top-0 z-40 flex h-16 items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 shadow-sm backdrop-blur lg:px-6 ${activeSection === "idr-readiness" ? "print:hidden" : ""}`}>
      <div className="flex min-w-0 items-center gap-3">
        <button className="focus-ring rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden" onClick={() => setMobileOpen((v) => !v)} aria-label={mobileOpen ? "Close navigation" : "Open navigation"}>{mobileOpen ? <X className="h-5 w-5"/> : <Menu className="h-5 w-5"/>}</button>
        <button onClick={() => navigate("dashboard")} className="flex shrink-0 items-center gap-2.5 text-left" aria-label="Provider Pre-IDR home"><span className="grid h-9 w-9 place-items-center rounded-xl bg-[var(--color-navy)] text-white shadow-sm"><Shield className="h-4 w-4"/></span><span><span className="block text-sm font-bold tracking-tight text-[var(--color-navy)]">Provider Pre-IDR</span><span className="hidden text-[10px] text-slate-500 sm:block">Claims &amp; dispute operations</span></span></button>
      </div>
      <form onSubmit={(e) => { e.preventDefault(); onGlobalSearchSubmit(search.trim()); }} className="hidden max-w-lg flex-1 md:block"><label className="relative block"><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search claim reference…" aria-label="Search claim reference" className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs outline-none transition focus:border-blue-500 focus:bg-white"/></label></form>
      <div className="flex items-center gap-2">
        <div className={`hidden items-center gap-2 rounded-full border px-2.5 py-1.5 text-[10px] font-semibold sm:flex ${backendHealthy === true ? "border-emerald-200 bg-emerald-50 text-emerald-800" : backendHealthy === false ? "border-rose-200 bg-rose-50 text-rose-800" : "border-slate-200 bg-slate-50 text-slate-600"}`}><span className={`h-1.5 w-1.5 rounded-full ${backendHealthy === true ? "bg-emerald-500" : backendHealthy === false ? "bg-rose-500" : "bg-slate-400"}`}/>{backendHealthy === true ? "API online" : backendHealthy === false ? "API offline" : "Checking"}</div>
        <div className="relative"><button aria-label="Notifications" aria-expanded={menu === "notifications"} onClick={() => setMenu(menu === "notifications" ? null : "notifications")} className="focus-ring relative rounded-xl border border-slate-200 p-2 text-slate-600 hover:bg-slate-50"><Bell className="h-4 w-4"/>{notifications.length > 0 && <span className="absolute -right-1 -top-1 grid h-4 min-w-4 place-items-center rounded-full bg-blue-700 px-1 text-[9px] font-bold text-white">{notifications.length}</span>}</button>{menu === "notifications" && <div className="absolute right-0 mt-2 w-[min(22rem,calc(100vw-2rem))] rounded-xl border border-slate-200 bg-white p-3 shadow-xl"><div className="flex items-center justify-between border-b border-slate-100 pb-2"><strong className="text-xs">Session activity</strong>{notifications.length > 0 && <button onClick={onClearNotifications} className="text-[11px] font-semibold text-blue-800 hover:underline">Clear</button>}</div>{notifications.length === 0 ? <p className="py-5 text-center text-xs text-slate-500">No activity events in this session.</p> : <ul className="mt-2 max-h-64 space-y-2 overflow-y-auto">{notifications.map((n) => <li key={n.id} className="rounded-lg bg-slate-50 p-2 text-xs"><div className="font-semibold">{n.title}</div><div className="mt-1 text-slate-600">{n.detail}</div></li>)}</ul>}</div>}</div>
        <div className="relative"><button aria-label="User account" aria-expanded={menu === "profile"} onClick={() => setMenu(menu === "profile" ? null : "profile")} className="focus-ring flex items-center gap-2 rounded-xl border border-slate-200 px-2.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"><UserCircle2 className="h-4 w-4 text-[var(--color-navy)]"/><span className="hidden max-w-32 truncate sm:inline">{user.display_name}</span><ChevronDown className="h-3 w-3 text-slate-400"/></button>{menu === "profile" && <div className="absolute right-0 mt-2 w-64 rounded-xl border border-slate-200 bg-white p-3 text-xs shadow-xl"><div className="font-semibold text-slate-900">{user.display_name}</div><div className="mt-0.5 break-all text-slate-500">{user.email}</div><div className="mt-2 text-[10px] text-slate-500">{user.roles.join(" · ") || "Workspace member"}</div><div className="mt-3 border-t border-slate-100 pt-2"><button onClick={() => { setMenu(null); navigate("settings"); }} className="block w-full rounded-lg px-2 py-2 text-left text-slate-700 hover:bg-slate-50">Settings &amp; preferences</button><button onClick={() => { setMenu(null); navigate("developer"); }} className="block w-full rounded-lg px-2 py-2 text-left text-slate-700 hover:bg-slate-50">Developer diagnostics</button><button onClick={onLogout} className="mt-1 flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left font-semibold text-rose-700 hover:bg-rose-50"><LogOut className="h-3.5 w-3.5"/>Sign out</button></div></div>}</div>
      </div>
    </header>
    {mobileOpen && <button aria-label="Close navigation overlay" className="fixed inset-16 z-20 bg-slate-950/30 lg:hidden" onClick={() => setMobileOpen(false)}/>}
    <div className="flex min-h-[calc(100vh-4rem)]">
      <aside className={`${mobileOpen ? "fixed inset-y-16 left-0 z-30 flex" : "hidden lg:flex"} ${collapsed ? "lg:w-[76px]" : "w-[268px]"} shrink-0 flex-col border-r border-[#142c4c] bg-[#142c4c] text-slate-100 transition-[width,transform] duration-200 ease-out ${activeSection === "idr-readiness" ? "print:hidden" : ""}`}>
        <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">{!collapsed && <span className="eyebrow text-blue-200/75">Workspace</span>}<button onClick={() => setCollapsed((v) => !v)} className="focus-ring hidden rounded-md p-1.5 text-slate-300 hover:bg-white/10 lg:inline-flex" aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}>{collapsed ? <ChevronRight className="h-4 w-4"/> : <ChevronLeft className="h-4 w-4"/>}</button></div>
        <nav className="flex-1 space-y-1 overflow-y-auto p-3" aria-label="Primary navigation">{NAV_GROUPS.filter((group) => !group.admin || user.permissions.includes("user:manage") || user.permissions.includes("role:assign")).map((group) => { const Icon = group.icon; const active = group.key ? activeSection === group.key : group.children?.some((c) => c.key === activeSection) ?? false; const children = group.children ?? []; if (group.key) return <button key={group.id} title={collapsed ? group.label : undefined} aria-current={active ? "page" : undefined} onClick={() => navigate(group.key!)} className={`focus-ring flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-xs font-semibold transition ${active ? group.admin ? "bg-amber-400/15 text-amber-200 ring-1 ring-amber-300/25" : "bg-[#28598e] text-white shadow-sm" : group.admin ? "text-amber-100/80 hover:bg-white/10" : "text-slate-200 hover:bg-white/10 hover:text-white"}`}><Icon className="h-4 w-4 shrink-0"/>{!collapsed && <span>{group.label}</span>}</button>; const open = expanded[group.id] ?? true; return <div key={group.id}><button title={collapsed ? group.label : undefined} onClick={() => collapsed ? navigate(children[0].key) : setExpanded((prev) => ({ ...prev, [group.id]: !open }))} aria-expanded={!collapsed && open} className={`focus-ring flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-xs font-semibold transition ${active ? "bg-white/10 text-white" : "text-slate-200 hover:bg-white/10"}`}><span className="flex items-center gap-3"><Icon className="h-4 w-4 shrink-0"/>{!collapsed && group.label}</span>{!collapsed && <ChevronDown className={`h-3.5 w-3.5 text-slate-400 transition-transform ${open ? "" : "-rotate-90"}`}/>}</button>{!collapsed && open && <div className="ml-5 mt-1 space-y-0.5 border-l border-white/15 pl-3">{children.map((child) => <button key={child.key} aria-current={activeSection === child.key ? "page" : undefined} onClick={() => navigate(child.key)} className={`focus-ring block w-full rounded-lg px-2.5 py-2 text-left text-[11px] transition ${activeSection === child.key ? "bg-[#28598e] font-semibold text-white" : "text-slate-300 hover:bg-white/10 hover:text-white"}`}>{child.label}</button>)}</div>}</div>; })}</nav>
        {!collapsed && <footer className="border-t border-white/10 px-4 py-3"><div className="text-[10px] text-slate-400">{activeSection === "developer" ? <span className="font-semibold text-amber-200">Technical diagnostics</span> : "Provider operations"}</div><div className="mt-1 text-[10px] text-slate-500">Sensitive actions require backend authorization</div></footer>}
      </aside>
      <main className="min-w-0 flex-1 px-4 py-5 sm:px-6 sm:py-7 lg:px-8 lg:py-8 print:px-0 print:py-0"><div className="mx-auto max-w-[1440px]"><div className={`mb-5 flex items-center gap-2 text-xs text-slate-500 ${activeSection === "idr-readiness" ? "print:hidden" : ""}`}><span>Workspace</span><span aria-hidden="true">/</span><span className="font-semibold text-slate-800">{SECTION_TITLES[activeSection]}</span></div><div className="page-enter">{children}</div></div></main>
    </div>
  </div>;
}
