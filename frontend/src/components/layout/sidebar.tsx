"use client";

import {
  BarChart3, Bot, FileSearch, FileText, FolderKanban, GitCompareArrows,
  LayoutDashboard, Network, ScrollText, Settings, ShieldAlert, ShieldCheck,
  UploadCloud, Workflow,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";

const groups: { label: string; items: { href: string; label: string; icon: React.ElementType }[] }[] = [
  {
    label: "Overview",
    items: [
      { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
      { href: "/projects", label: "Projects", icon: FolderKanban },
    ],
  },
  {
    label: "Pipeline",
    items: [
      { href: "/upload", label: "Upload Center", icon: UploadCloud },
      { href: "/processing", label: "Processing", icon: Workflow },
    ],
  },
  {
    label: "Workspace",
    items: [
      { href: "/analysis", label: "Analysis", icon: FileSearch },
      { href: "/contracts", label: "Contract Viewer", icon: FileText },
      { href: "/compare", label: "Compare", icon: GitCompareArrows },
      { href: "/graph", label: "Knowledge Graph", icon: Network },
      { href: "/copilot", label: "AI Copilot", icon: Bot },
    ],
  },
  {
    label: "Governance",
    items: [
      { href: "/risks", label: "Risk Dashboard", icon: ShieldAlert },
      { href: "/compliance", label: "Compliance", icon: ShieldCheck },
      { href: "/reports", label: "Reports", icon: BarChart3 },
    ],
  },
];

export function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-800 bg-slate-950 text-slate-200 shadow-[inset_-1px_0_0_rgb(255_255_255/0.04)] lg:flex">
      <Link href="/dashboard" className="flex items-center gap-3 px-5 py-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white shadow-[0_12px_28px_-18px_rgb(37_99_235)]">
          <ScrollText className="h-4.5 w-4.5" size={18} />
        </div>
        <div>
          <p className="text-sm font-semibold leading-none text-white">LexGuard AI</p>
          <p className="mt-1 text-[11px] font-medium text-slate-400">Policy Intelligence</p>
        </div>
      </Link>

      <nav className="flex-1 space-y-6 overflow-y-auto px-3 pb-5 scrollbar-thin">
        {groups.map((group) => (
          <div key={group.label}>
            <p className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500">
              {group.label}
            </p>
            <div className="space-y-1">
              {group.items.map((item) => {
                const active = pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={cn(
                      "group relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-all",
                      active
                        ? "bg-white text-slate-950 shadow-[0_16px_32px_-24px_rgb(15_23_42)]"
                        : "text-slate-400 hover:bg-white/7 hover:text-white",
                    )}
                  >
                    {active && <span className="absolute -left-3 h-6 w-1 rounded-r-full bg-blue-500" />}
                    <item.icon className={cn("h-4 w-4", active ? "text-blue-600" : "text-slate-500 group-hover:text-slate-200")} />
                    {item.label}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      <div className="border-t border-slate-800 px-3 py-4">
        <Link
          href="/settings"
          className={cn(
            "flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-all",
            pathname.startsWith("/settings")
              ? "bg-white text-slate-950"
              : "text-slate-400 hover:bg-white/7 hover:text-white",
          )}
        >
          <Settings className="h-4 w-4" />
          Settings
        </Link>
      </div>
    </aside>
  );
}
