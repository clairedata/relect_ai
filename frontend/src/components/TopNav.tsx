"use client";

import { useEffect, useState } from "react";
import { Bell, ChevronDown, User } from "lucide-react";
import type { Batch, HealthInfo } from "@/lib/types";

interface TopNavProps {
  batches: Batch[];
  activeBatchId: number | null;
  onSelectBatch: (batchId: number | null) => void;
  username: string;
  onChangeUsername: (name: string) => void;
  health: HealthInfo | null;
  progressPercent: number;
  validatedCount: number;
  totalCount: number;
  alertCount: number;
}

export function TopNav({
  batches,
  activeBatchId,
  onSelectBatch,
  username,
  onChangeUsername,
  health,
  progressPercent,
  validatedCount,
  totalCount,
  alertCount,
}: TopNavProps) {
  const [showNotifs, setShowNotifs] = useState(false);
  const [draftUsername, setDraftUsername] = useState(username);

  useEffect(() => {
    setDraftUsername(username);
  }, [username]);

  const commitUsername = () => {
    const cleaned = draftUsername.trim() || "operateur_lan";
    if (cleaned !== username) {
      onChangeUsername(cleaned);
    }
  };

  return (
    <header className="sticky top-0 z-40 flex h-14 items-center justify-between gap-4 border-b border-[#2A2F3D] bg-[#181B23] px-4">
      {/* Left: Geometric Purple Logo + Title + Study Selector */}
      <div className="flex min-w-0 items-center gap-3">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[#7C3AED] to-[#6366F1] shadow-md shadow-indigo-950/50">
          <svg viewBox="0 0 24 24" className="h-4 w-4 text-white" fill="currentColor">
            <path d="M12 2L21 7.5V16.5L12 22L3 16.5V7.5L12 2ZM12 5.2L6 8.8V15.2L12 18.8L18 15.2V8.8L12 5.2Z" />
          </svg>
        </div>

        <h1 className="truncate text-sm font-bold tracking-wider text-white uppercase">
          MARKET CHECK - CONTRÔLE DE MASSE
        </h1>

        <div className="relative hidden sm:block">
          <select
            value={activeBatchId === null ? "DEMO" : String(activeBatchId)}
            onChange={(e) => {
              const val = e.target.value;
              onSelectBatch(val === "DEMO" ? null : Number(val));
            }}
            className="appearance-none rounded-lg border border-[#2A2F3D] bg-[#0F1117] py-1.5 pl-3 pr-8 text-xs font-medium text-gray-200 focus:border-[#6366F1] focus:outline-none"
          >
            {batches.map((b) => (
              <option key={b.batch_id} value={String(b.batch_id)}>
                Étude : Lot #{b.batch_id} — {b.survey_name}
              </option>
            ))}
            <option value="DEMO">Étude : Baromètre Satisfaction 2026 (Démo)</option>
          </select>
          <ChevronDown className="pointer-events-none absolute right-2.5 top-2 h-3.5 w-3.5 text-gray-400" />
        </div>
      </div>

      {/* Right: Read-only shield + AI Engine Status + Progression + Notification Bell + User Avatar */}
      <div className="flex shrink-0 items-center gap-2.5">
        {health && (
          <div
            title="Aucune écriture autorisée vers SQL Server Askia (ASKIA_READ_ONLY)"
            className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold xl:flex ${
              health.askia_read_only !== false
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                : "border-rose-500/40 bg-rose-500/15 text-rose-300"
            }`}
          >
            {health.askia_read_only !== false
              ? "🔒 Serveur : Lecture seule"
              : "⚠ Serveur : Écriture active"}
          </div>
        )}

        {health && (
          <div
            title={
              health.llm_provider === "mock"
                ? "Mode MOCK actif : configurez LLM_PROVIDER=openai et LLM_API_KEY dans .env puis redémarrez le backend"
                : `Modèle actif : ${health.llm_model}`
            }
            className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold lg:flex ${
              health.llm_provider === "mock"
                ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                : "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                health.llm_provider === "mock" ? "bg-amber-400" : "bg-emerald-400"
              }`}
            />
            {health.llm_provider === "mock"
              ? "IA : MOCK (sans clé API)"
              : `IA : ${health.llm_provider} (${health.llm_model})`}
          </div>
        )}

        <div className="hidden items-center gap-2 text-xs font-medium md:flex">
          <span className="font-bold text-[#10B981]">{progressPercent}%</span>
          <span className="text-gray-300">
            Progression <span className="text-gray-500">|</span> {validatedCount}/{totalCount} Validés
          </span>
        </div>

        <div className="relative">
          <button
            type="button"
            onClick={() => setShowNotifs((v) => !v)}
            title="Notifications et état connexion"
            className="relative rounded-lg border border-[#2A2F3D] bg-[#0F1117] p-1.5 text-gray-300 transition hover:border-indigo-500/60 hover:text-white"
          >
            <Bell className="h-4 w-4" />
            {alertCount > 0 && (
              <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#EF4444] px-1 text-[10px] font-bold text-white">
                {alertCount}
              </span>
            )}
          </button>

          {showNotifs && (
            <div className="absolute right-0 mt-2 w-72 rounded-xl border border-[#2A2F3D] bg-[#181B23] p-3 text-xs shadow-2xl">
              <div className="mb-2 font-semibold text-white">État du système</div>
              <div className="space-y-1.5 text-gray-300">
                <div>
                  Base Askia :{" "}
                  <strong className="text-white">
                    {health?.app_mode === "sqlserver" ? "SQL Server (SELECT uniquement)" : "Bac à sable local"}
                  </strong>
                </div>
                <div>
                  Moteur IA :{" "}
                  <strong className="text-[#818CF8]">
                    {health ? `${health.llm_provider} (${health.llm_model})` : "local"}
                  </strong>
                </div>
                <div>
                  Alertes en cours : <strong className="text-[#EF4444]">{alertCount}</strong>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2 rounded-full border border-[#2A2F3D] bg-[#0F1117] py-1 pl-2 pr-3">
          <div className="flex h-6 w-6 items-center justify-center rounded-full bg-[#6366F1]/25 text-[#818CF8]">
            <User className="h-3.5 w-3.5" />
          </div>
          <input
            type="text"
            value={draftUsername}
            onChange={(e) => setDraftUsername(e.target.value)}
            onBlur={commitUsername}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                commitUsername();
                e.currentTarget.blur();
              }
            }}
            aria-label="Utilisateur connecté"
            className="w-20 bg-transparent text-xs font-medium text-gray-200 focus:outline-none"
          />
        </div>
      </div>
    </header>
  );
}
