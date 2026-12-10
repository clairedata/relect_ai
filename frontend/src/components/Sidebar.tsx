"use client";

import { useEffect, useState, type ReactNode } from "react";
import {
  Database,
  FolderKanban,
  History,
  Keyboard,
  ListChecks,
  Lock,
  ShieldAlert,
  Sparkles,
  UserRound,
} from "lucide-react";
import type { HealthInfo } from "@/lib/types";

export type AppView = "review" | "extract" | "batches" | "history";

interface SidebarProps {
  view: AppView;
  onChangeView: (view: AppView) => void;
  batchCount: number;
  health: HealthInfo | null;
  healthError: boolean;
  username: string;
  onChangeUsername: (name: string) => void;
  onShowShortcuts: () => void;
}

export function Sidebar({
  view,
  onChangeView,
  batchCount,
  health,
  healthError,
  username,
  onChangeUsername,
  onShowShortcuts,
}: SidebarProps) {
  const [draft, setDraft] = useState(username);
  useEffect(() => setDraft(username), [username]);

  const commit = () => {
    const cleaned = draft.trim();
    if (cleaned && cleaned !== username) onChangeUsername(cleaned);
    else setDraft(username);
  };

  return (
    <aside className="sticky top-0 flex h-screen w-16 shrink-0 flex-col bg-sidebar text-slate-300 lg:w-60">
      <div className="flex items-center gap-2.5 px-4 py-5 lg:px-5">
        <div className="flex h-8 w-8 items-center justify-center rounded-md bg-brand-600 text-white">
          <ListChecks className="h-4.5 w-4.5" />
        </div>
        <div className="hidden leading-tight lg:block">
          <div className="text-sm font-semibold text-white">Market Check</div>
          <div className="text-[11px] text-slate-400">Relecture des ouvertes</div>
        </div>
      </div>

      <nav className="flex-1 space-y-0.5 px-2 lg:px-3" aria-label="Navigation principale">
        <NavItem
          active={view === "review"}
          onClick={() => onChangeView("review")}
          icon={<ListChecks className="h-4 w-4" />}
          label="Relecture"
        />
        <NavItem
          active={view === "extract"}
          onClick={() => onChangeView("extract")}
          icon={<Database className="h-4 w-4" />}
          label="Nouvelle extraction"
        />
        <NavItem
          active={view === "batches"}
          onClick={() => onChangeView("batches")}
          icon={<FolderKanban className="h-4 w-4" />}
          label="Lots"
          count={batchCount}
        />
        <NavItem
          active={view === "history"}
          onClick={() => onChangeView("history")}
          icon={<History className="h-4 w-4" />}
          label="Historique"
        />
      </nav>

      <div className="hidden space-y-3 border-t border-white/10 px-4 py-4 text-xs lg:block">
        {healthError ? (
          <StatusLine tone="danger" icon={<ShieldAlert className="h-3.5 w-3.5" />}>
            Serveur API injoignable
          </StatusLine>
        ) : health ? (
          <>
            <StatusLine
              tone={health.askia_read_only !== false ? "ok" : "danger"}
              icon={
                health.askia_read_only !== false ? (
                  <Lock className="h-3.5 w-3.5" />
                ) : (
                  <ShieldAlert className="h-3.5 w-3.5" />
                )
              }
              title={
                health.askia_read_only !== false
                  ? "Aucune écriture n'est envoyée vers Askia (ASKIA_READ_ONLY=true)"
                  : "Les validations poussées écrivent réellement dans Askia"
              }
            >
              {health.app_mode === "sqlserver" ? "SQL Server" : "Bac à sable"} ·{" "}
              {health.askia_read_only !== false ? "lecture seule" : "écriture active"}
            </StatusLine>
            {health.askia_read_only !== false && (health.askia_writable_survey_ids ?? []).length > 0 && (
              <StatusLine
                tone="warn"
                icon={<ShieldAlert className="h-3.5 w-3.5" />}
                title="Études de test pour lesquelles les validations sont écrites directement dans Askia"
              >
                Écriture autorisée : étude{" "}
                {(health.askia_writable_survey_ids ?? []).map((id) => `#${id}`).join(", ")}
              </StatusLine>
            )}
            <StatusLine
              tone={health.llm_provider === "mock" ? "warn" : "ok"}
              icon={<Sparkles className="h-3.5 w-3.5" />}
            >
              {health.llm_provider === "mock" ? "IA simulée (sans clé)" : `IA · ${health.llm_model}`}
            </StatusLine>
          </>
        ) : null}

        <label className="flex items-center gap-2 rounded-md bg-white/5 px-2.5 py-2 focus-within:ring-1 focus-within:ring-brand-500">
          <UserRound className="h-4 w-4 shrink-0 text-slate-400" />
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
            }}
            aria-label="Nom du relecteur"
            className="min-w-0 flex-1 bg-transparent text-sm text-white placeholder:text-slate-500 focus:outline-none"
            placeholder="Votre nom"
          />
        </label>

        <button
          type="button"
          onClick={onShowShortcuts}
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-slate-400 transition hover:bg-white/5 hover:text-white"
        >
          <Keyboard className="h-4 w-4" />
          Raccourcis clavier
        </button>
      </div>
    </aside>
  );
}

function NavItem({
  active,
  onClick,
  icon,
  label,
  count,
}: {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  label: string;
  count?: number;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-current={active ? "page" : undefined}
      className={`flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm transition ${
        active ? "bg-white/10 font-medium text-white" : "text-slate-400 hover:bg-white/5 hover:text-white"
      }`}
    >
      {icon}
      <span className="hidden flex-1 text-left lg:block">{label}</span>
      {count !== undefined && count > 0 && (
        <span className="hidden rounded-full bg-white/10 px-1.5 text-[11px] tabular-nums text-slate-300 lg:inline">
          {count}
        </span>
      )}
    </button>
  );
}

function StatusLine({
  tone,
  icon,
  children,
  title,
}: {
  tone: "ok" | "warn" | "danger";
  icon: ReactNode;
  children: ReactNode;
  title?: string;
}) {
  const color = { ok: "text-emerald-400", warn: "text-amber-400", danger: "text-red-400" }[tone];
  return (
    <div className="flex items-center gap-2 text-slate-300" title={title}>
      <span className={color}>{icon}</span>
      <span className="truncate">{children}</span>
    </div>
  );
}
