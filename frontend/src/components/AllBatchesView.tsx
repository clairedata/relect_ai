"use client";

import { useMemo, useState } from "react";
import { ArrowRight, RefreshCw, Search } from "lucide-react";
import type { Batch } from "@/lib/types";

interface AllBatchesViewProps {
  batches: Batch[];
  activeBatchId: number | null;
  onOpenReview: (batchId: number) => void;
  onRefreshBatches: () => Promise<void>;
}

const STATUS_BADGE: Record<Batch["status"], string> = {
  EXTRACTING: "border-white/10 bg-white/10 text-zinc-200",
  ANALYZING_AI: "border-indigo-400/30 bg-indigo-500/20 text-[#9aa7ff] animate-pulse",
  READY_FOR_REVIEW: "border-orange-400/30 bg-orange-500/20 text-orange-300",
  COMPLETED: "border-emerald-400/30 bg-emerald-500/20 text-emerald-300",
};

export function AllBatchesView({
  batches,
  activeBatchId,
  onOpenReview,
  onRefreshBatches,
}: AllBatchesViewProps) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return batches;
    return batches.filter(
      (b) =>
        b.survey_name.toLowerCase().includes(q) ||
        String(b.batch_id).includes(q) ||
        String(b.survey_id).includes(q) ||
        b.created_by.toLowerCase().includes(q)
    );
  }, [batches, query]);

  return (
    <section className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-6 shadow-xl">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white">
            Tous les lots extraits ({batches.length})
          </h2>
          <p className="text-xs text-zinc-400">
            Historique complet des lots d&apos;extraction et de relecture IA.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-2 h-3.5 w-3.5 text-zinc-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Rechercher étude ou lot..."
              className="w-56 rounded-full border border-white/15 bg-white/[0.06] py-1.5 pl-8 pr-3 text-xs text-white placeholder-zinc-500 focus:border-indigo-400/60 focus:outline-none"
            />
          </div>
          <button
            type="button"
            onClick={() => void onRefreshBatches()}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-white/15"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Actualiser
          </button>
        </div>
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-white/15 bg-white/[0.02] p-8 text-center text-sm text-zinc-400">
          Aucun lot ne correspond à cette recherche.
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((b) => {
            const isCurrent = b.batch_id === activeBatchId;
            return (
              <div
                key={b.batch_id}
                className={`rounded-2xl border p-4 transition ${
                  isCurrent
                    ? "border-indigo-400/40 bg-indigo-500/10"
                    : "border-white/10 bg-white/[0.03] hover:border-white/20 hover:bg-white/[0.06]"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-white">
                        Lot #{b.batch_id} — {b.survey_name}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                          STATUS_BADGE[b.status]
                        }`}
                      >
                        {b.status}
                      </span>
                      {isCurrent && (
                        <span className="rounded-full bg-indigo-500/30 px-2 py-0.5 text-[10px] font-semibold text-[#a8b3ff]">
                          Lot en cours
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-zinc-400">
                      Étude #{b.survey_id} • Créé par{" "}
                      <strong className="text-zinc-200">{b.created_by}</strong> •{" "}
                      {new Date(b.created_at + "Z").toLocaleString("fr-FR")}
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={() => onOpenReview(b.batch_id)}
                    className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-4 py-1.5 text-xs font-semibold text-white ring-1 ring-white/20 hover:bg-white/25"
                  >
                    Ouvrir la relecture
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-7">
                  <StatBox label="Total" value={b.stats.total} tone="text-white" />
                  <StatBox label="Anomalies" value={b.stats.semantic_anomaly} tone="text-[#ff6b3d]" />
                  <StatBox label="Ortho Fix" value={b.stats.ortho_fix} tone="text-[#8f9eff]" />
                  <StatBox
                    label="Incohérences"
                    value={b.stats.incoherent_interviews ?? 0}
                    tone="text-orange-300"
                  />
                  <StatBox label="Propres" value={b.stats.clean} tone="text-emerald-400" />
                  <StatBox label="Validés" value={b.stats.approved} tone="text-indigo-300" />
                  <StatBox label="Poussés SQL" value={b.stats.pushed} tone="text-emerald-300" />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

function StatBox({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: string;
}) {
  return (
    <div className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2">
      <div className={`text-lg font-bold ${tone}`}>{value}</div>
      <div className="text-[10px] font-medium uppercase tracking-wide text-zinc-400">{label}</div>
    </div>
  );
}
