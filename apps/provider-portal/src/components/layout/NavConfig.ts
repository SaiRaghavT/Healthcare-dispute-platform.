import {
  Code2,
  FileCheck2,
  Files,
  GitBranch,
  LayoutDashboard,
  Plug,
  Scale,
  Settings,
  type LucideIcon,
} from "lucide-react";
import type { NavSection } from "../../types/ui";

export interface NavChildItem {
  key: NavSection;
  label: string;
}

export interface NavGroupItem {
  id: string;
  label: string;
  icon: LucideIcon;
  key?: NavSection;
  children?: NavChildItem[];
  admin?: boolean;
}

export const NAV_GROUPS: NavGroupItem[] = [
  { id: "overview", label: "Executive overview", icon: LayoutDashboard, key: "dashboard" },
  {
    id: "claims", label: "Claims", icon: Files,
    children: [
      { key: "claims-list", label: "Work queue" },
      { key: "analysis-run", label: "A02 analysis" },
      { key: "analysis-history", label: "Analysis history" },
    ],
  },
  {
    id: "disputes", label: "Disputes", icon: Scale,
    children: [
      { key: "disputes", label: "Dispute queue" },
      { key: "dispute-workspace", label: "Dispute workspace" },
      { key: "negotiation", label: "Negotiation center" },
      { key: "idr-readiness", label: "IDR readiness" },
    ],
  },
  {
    id: "evidence", label: "Evidence & operations", icon: FileCheck2,
    children: [
      { key: "evidence", label: "Evidence center" },
      { key: "deadlines", label: "Deadlines & tasks" },
      { key: "payer-intelligence", label: "Payer intelligence" },
    ],
  },
  { id: "workflows", label: "Agent operations", icon: GitBranch, key: "workflows" },
  { id: "integrations", label: "Integrations", icon: Plug, key: "integrations" },
  { id: "settings", label: "Settings & audit", icon: Settings, key: "settings" },
  { id: "developer", label: "Developer mode", icon: Code2, key: "developer", admin: true },
];

export const SECTION_TITLES: Record<NavSection, string> = {
  dashboard: "Executive overview",
  "claims-list": "Claims work queue",
  disputes: "Dispute queue",
  "dispute-workspace": "Dispute workspace",
  negotiation: "Negotiation center",
  "idr-readiness": "IDR readiness review",
  evidence: "Evidence center",
  deadlines: "Deadlines & tasks",
  "payer-intelligence": "Revenue & payer intelligence",
  "analysis-run": "A02 claim analysis",
  "analysis-history": "Analysis history",
  workflows: "Agent operations",
  integrations: "Integrations",
  developer: "Developer mode",
  settings: "Settings",
  audit: "Audit activity",
};
