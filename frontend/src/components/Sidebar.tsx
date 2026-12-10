"use client";

import type { ReactNode } from "react";
import {
  Database,
  FolderKanban,
  History,
  Keyboard,
  KeyRound,
  ListChecks,
  Lock,
  LogOut,
  ShieldAlert,
  Sparkles,
  Users,
  WandSparkles,
} from "lucide-react";
import type { Account, HealthInfo } from "@/lib/types";

export type AppView = "review" | "extract" | "batches" | "history" | "users";

interface SidebarProps {
  view: AppView;
  onChangeView: (view: AppView) => void;
  batchCount: number;
  health: HealthInfo | null;
  healthError: boolean;
  account: Account;
  onShowInstructions: () => void;
  onChangePassword: () => void;
  onLogout: () => void;
  onShowShortcuts: () => void;
}

export function Sidebar({
  view,
  onChangeView,
  batchCount,
  health,
  healthError,
  account,
  onShowInstructions,
  onChangePassword,
  onLogout,
  onShowShortcuts,
}: SidebarProps) {
  const isAdmin = account.role === "admin";
  const writable = health?.askia_writable_survey_ids ?? [];

  return (
    <aside className="sticky top-0 flex h-screen w-16 shrink-0 flex-col bg-sidebar text-slate-300 lg:w-60">
      <div className="flex items-center gap-2.5 px-4 py-5 lg:px-5">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-brand-600 text-white">
          <ListChecks className="h-4.5 w-4.5" />
        </div>
        <div className="hidden leading-tight lg:block">
          <div className="text-sm font-semibold text-white">Market Check</div>
          <div className="text-[11px] text-slate-400">Relecture des ouvertes</div>
        </div>
      </div>

      <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 lg:px-3" aria-label="Navigation principale">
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

        <div className="px-3 pt-5 pb-1.5 text-[11px] font-medium tracking-wide text-slate-500 uppercase max-lg:hidden">
          Paramètres
        </div>
        <div className="my-3 border-t border-white/10 lg:hidden" />
        <NavItem
          active={false}
          onClick={onShowInstructions}
          icon={<WandSparkles className="h-4 w-4" />}
          label="Instructions IA"
        />
        {isAdmin && (
          <NavItem
            active={view === "users"}
            onClick={() => onChangeView("users")}
            icon={<Users className="h-4 w-4" />}
            label="Utilisateurs"
          />
        )}
      </nav>

      <div className="space-y-3 border-t border-white/10 px-2 py-4 text-xs lg:px-4">
        <div className="hidden space-y-2 lg:block">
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
              >
                {health.app_mode === "sqlserver" ? "SQL Server" : "Bac à sable"} ·{" "}
                {health.askia_read_only !== false ? "lecture seule" : "écriture active"}
              </StatusLine>
              {health.askia_read_only !== false && writable.length > 0 && (
                <StatusLine tone="warn" icon={<ShieldAlert className="h-3.5 w-3.5" />}>
                  Écriture autorisée : étude {writable.map((id) => `#${id}`).join(", ")}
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
        </div>

        <div className="rounded-md bg-white/5 p-2 lg:px-2.5">
          <div
            className="flex items-center gap-2"
            title={`${account.username} · ${isAdmin ? "Administrateur" : "Relecteur"}`}
          >
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand-600 text-xs font-semibold text-white uppercase">
              {(account.display_name || account.username).slice(0, 1)}
            </div>
            <div className="hidden min-w-0 flex-1 leading-tight lg:block">
              <div className="truncate text-sm text-white">{account.display_name || account.username}</div>
              <div className="text-[11px] text-slate-400">{isAdmin ? "Administrateur" : "Relecteur"}</div>
            </div>
          </div>
          <div className="mt-2 flex flex-col gap-0.5 lg:flex-row">
            <IconButton
              onClick={onChangePassword}
              label="Changer de mot de passe"
              icon={<KeyRound className="h-4 w-4" />}
            />
            <IconButton onClick={onShowShortcuts} label="Raccourcis clavier" icon={<Keyboard className="h-4 w-4" />} />
            <IconButton onClick={onLogout} label="Se déconnecter" icon={<LogOut className="h-4 w-4" />} />
          </div>
        </div>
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

function IconButton({ onClick, label, icon }: { onClick: () => void; label: string; icon: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      className="flex flex-1 items-center justify-center rounded p-1.5 text-slate-400 transition hover:bg-white/10 hover:text-white"
    >
      {icon}
    </button>
  );
}

function StatusLine({
  tone,
  icon,
  children,
}: {
  tone: "ok" | "warn" | "danger";
  icon: ReactNode;
  children: ReactNode;
}) {
  const color = { ok: "text-emerald-400", warn: "text-amber-400", danger: "text-red-400" }[tone];
  return (
    <div className="flex items-center gap-2 text-slate-300">
      <span className={color}>{icon}</span>
      <span className="truncate">{children}</span>
    </div>
  );
}
