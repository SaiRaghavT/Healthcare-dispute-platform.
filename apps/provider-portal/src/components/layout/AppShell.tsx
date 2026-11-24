import React, { useState } from 'react';
import {
  LayoutDashboard,
  Files,
  Layers,
  Handshake,
  BarChart3,
  Network,
  Settings,
  LogOut,
  Bell,
  Search,
  Shield,
  Menu,
  X,
} from 'lucide-react';
import type { PortalUser } from '../../services/api';
import { DashboardView } from '../../features/dashboard/DashboardView';
import { ClaimsWorkspace } from '../../features/claims/ClaimsWorkspace';
import { DeadlineReview } from '../../features/deadlines/DeadlineReview';

export type NavTab =
  | 'dashboard'
  | 'claims'
  | 'eligibility-batching'
  | 'negotiation'
  | 'analytics'
  | 'integrations'
  | 'settings';

interface AppShellProps {
  user: PortalUser;
  onLogout: () => void;
}

export const AppShell: React.FC<AppShellProps> = ({ user, onLogout }) => {
  const [activeTab, setActiveTab] = useState<NavTab>('dashboard');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');

  const navItems = [
    {
      id: 'dashboard' as NavTab,
      label: 'Dashboard',
      icon: LayoutDashboard,
      badge: null,
      description: 'Executive KPIs, dispute pipeline & deadlines',
    },
    {
      id: 'claims' as NavTab,
      label: 'Claims',
      icon: Files,
      badge: null,
      description: 'Intake, analysis, underpayment & evidence',
    },
    {
      id: 'eligibility-batching' as NavTab,
      label: 'IDR Eligibility & Batching',
      icon: Layers,
      badge: null,
      description: 'Eligibility, deadlines, evidence readiness & batching',
    },
    {
      id: 'negotiation' as NavTab,
      label: 'Negotiation',
      icon: Handshake,
      badge: null,
      description: 'Strategy, BATNA, negotiation packets & CRM tracking',
    },
    {
      id: 'analytics' as NavTab,
      label: 'Intelligence & Analytics',
      icon: BarChart3,
      badge: null,
      description: 'Payer trends, root-cause insights & financial analytics',
    },
    {
      id: 'integrations' as NavTab,
      label: 'Integrations',
      icon: Network,
      badge: null,
      description: 'Billing/HIS/PMS, databases & external connectivity',
    },
  ];

  return (
    <div className="min-h-screen bg-[#f8fafc] text-slate-800 flex flex-col antialiased">
      {/* Top Header */}
      <header className="sticky top-0 z-30 h-16 bg-white border-b border-slate-200/80 px-4 sm:px-6 flex items-center justify-between shadow-xs">
        <div className="flex items-center gap-3">
          {/* Mobile hamburger */}
          <button
            type="button"
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            className="lg:hidden p-2 rounded-lg text-slate-600 hover:bg-slate-100 transition-colors"
            aria-label="Toggle Navigation"
          >
            {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>

          {/* Brand Logo in header */}
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-[#0c2340] text-white flex items-center justify-center shadow-xs">
              <Shield className="w-5 h-5 text-blue-300" />
            </div>
            <div>
              <span className="block text-sm font-extrabold text-[#0c2340] leading-none tracking-tight">
                Pre IDR Engine
              </span>
              <span className="block text-[11px] font-semibold text-slate-500 mt-0.5 truncate max-w-[220px] sm:max-w-xs">
                Metro Health Center 5 • {user.display_name || user.email}
              </span>
            </div>
          </div>
        </div>

        {/* Global Search Bar */}
        <div className="hidden md:flex items-center max-w-md w-full mx-6">
          <div className="relative w-full">
            <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search claims, CPT codes, payers, dispute IDs..."
              className="w-full pl-9 pr-4 py-2 text-xs sm:text-sm bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-[#003883]/15 focus:border-[#003883] focus:bg-white transition-all placeholder-slate-400"
            />
          </div>
        </div>

        {/* Header Right Actions */}
        <div className="flex items-center gap-2.5">
          <div className="hidden lg:flex items-center gap-2 px-3 py-1.5 bg-blue-50/80 border border-blue-200 rounded-xl text-xs font-bold text-[#003883]">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            <span>Metro Health Center 5</span>
          </div>

          {/* Notifications */}
          <button
            type="button"
            className="p-2 rounded-xl text-slate-500 hover:text-slate-700 hover:bg-slate-100 relative transition-colors"
            aria-label="Notifications"
          >
            <Bell className="w-4 h-4 sm:w-5 sm:h-5" />
            <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-rose-500 ring-2 ring-white" />
          </button>

          {/* User profile dropdown trigger */}
          <div className="flex items-center gap-2 pl-2 border-l border-slate-200">
            <div className="w-8 h-8 rounded-full bg-[#003883]/10 text-[#003883] font-bold text-xs flex items-center justify-center">
              {user.email ? user.email[0].toUpperCase() : 'P'}
            </div>
            <div className="hidden xl:block text-left">
              <span className="block text-xs font-bold text-[#0c2340] truncate max-w-[140px]">
                {user.display_name || user.email}
              </span>
            </div>
          </div>
        </div>
      </header>

      {/* Main Workspace: Sidebar + Content */}
      <div className="flex-1 flex overflow-hidden">
        {/* ============================================================== */}
        {/* SIDEBAR: The Fixed 5 Tabs + Utilities                          */}
        {/* ============================================================== */}
        <aside
          className={`fixed lg:static inset-y-16 left-0 z-20 w-64 bg-[#0c2340] text-slate-200 flex flex-col justify-between p-4 transition-transform duration-200 ease-in-out lg:translate-x-0 ${mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'
            }`}
        >
          {/* Top Section: Nav items */}
          <div className="space-y-6">
            <div>
              <p className="px-3 text-[11px] font-bold uppercase tracking-wider text-slate-400 mb-2">
                Navigation
              </p>
              <nav className="space-y-1.5">
                {navItems.map((item) => {
                  const Icon = item.icon;
                  const isActive = activeTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setActiveTab(item.id);
                        setMobileMenuOpen(false);
                      }}
                      className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-semibold transition-all duration-150 text-left ${isActive
                          ? 'bg-[#003883] text-white shadow-xs font-bold'
                          : 'text-slate-300 hover:text-white hover:bg-white/5'
                        }`}
                    >
                      <div className="flex items-center gap-3">
                        <Icon className={`w-5 h-5 flex-shrink-0 ${isActive ? 'text-white' : 'text-slate-400'}`} />
                        <span>{item.label}</span>
                      </div>
                      {item.badge && (
                        <span className="px-2 py-0.5 text-xs font-extrabold rounded-full bg-rose-500 text-white shadow-xs">
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </nav>
            </div>
          </div>

          {/* Bottom Section: Settings & Sign Out */}
          <div className="pt-4 border-t border-white/10 space-y-1.5">
            <button
              type="button"
              onClick={() => {
                setActiveTab('settings');
                setMobileMenuOpen(false);
              }}
              className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-semibold transition-colors text-left ${activeTab === 'settings'
                  ? 'bg-[#003883] text-white'
                  : 'text-slate-300 hover:text-white hover:bg-white/5'
                }`}
            >
              <Settings className="w-5 h-5 text-slate-400" />
              <span>Settings</span>
            </button>

            <button
              type="button"
              onClick={onLogout}
              className="w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-semibold text-rose-300 hover:text-white hover:bg-rose-500/15 transition-colors text-left"
            >
              <LogOut className="w-5 h-5 text-rose-400" />
              <span>Sign Out</span>
            </button>
          </div>
        </aside>

        {/* Mobile backdrop */}
        {mobileMenuOpen && (
          <div
            className="fixed inset-0 bg-slate-900/40 z-10 lg:hidden"
            onClick={() => setMobileMenuOpen(false)}
          />
        )}

        {/* ============================================================== */}
        {/* MAIN VIEW CONTENT AREA                                         */}
        {/* ============================================================== */}
        <main className="flex-1 overflow-y-auto p-4 sm:p-6 lg:p-8">
          {activeTab === 'dashboard' && <DashboardView onNavigate={(tab) => setActiveTab(tab)} />}
          {activeTab === 'claims' && <ClaimsWorkspace />}
          {activeTab === 'eligibility-batching' && <DeadlineReview />}
          {activeTab === 'negotiation' && <GenericWorkInProgress tabName="Negotiation" icon={Handshake} subtitle="Negotiation Strategy (A13), Confidential BATNA, IDR Preparation (A15 Phase 1 / Phase 2) & CRM Integration" />}
          {activeTab === 'analytics' && <GenericWorkInProgress tabName="Intelligence & Analytics" icon={BarChart3} subtitle="Payer Trends & Root Causes (A14) and Dispute Financial Economics (A12)" />}
          {activeTab === 'integrations' && <GenericWorkInProgress tabName="Integrations" icon={Network} subtitle="HIS/PMS/Billing Connectors, Databases, APIs & External Gateways" />}
          {activeTab === 'settings' && <GenericWorkInProgress tabName="Settings" icon={Settings} subtitle="User Management, Roles, Permissions & Engine Configuration" />}
        </main>
      </div>
    </div>
  );
};

const GenericWorkInProgress: React.FC<{
  tabName: string;
  icon: React.ComponentType<{ className?: string }>;
  subtitle?: string;
}> = ({
  tabName,
  icon: Icon,
  subtitle,
}) => (
    <div className="max-w-5xl mx-auto space-y-6">
      <div className="bg-white rounded-2xl border border-slate-200/80 p-8 sm:p-12 text-center shadow-xs">
        <div className="w-14 h-14 rounded-2xl bg-[#003883]/10 text-[#003883] flex items-center justify-center mx-auto mb-4">
          <Icon className="w-7 h-7" />
        </div>
        <h2 className="text-xl sm:text-2xl font-bold text-[#0c2340] tracking-tight">{tabName}</h2>
        <p className="text-slate-600 text-sm max-w-lg mx-auto mt-2 font-medium leading-relaxed">
          {subtitle || `This section is ready to connect with your active database records for ${tabName.toLowerCase()}.`}
        </p>
      </div>
    </div>
  );
