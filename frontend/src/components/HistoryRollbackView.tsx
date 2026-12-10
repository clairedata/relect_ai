"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Layers, RotateCcw, Search } from "lucide-react";
import { DiffViewer } from "@/components/DiffViewer";
import { qcApi } from "@/lib/api";
import type { RollbackResult, VersionHistoryEntry } from "@/lib/types";

interface HistoryRollbackViewProps {
  username: string;
  initialSurveyId?: number | null;
}

export function HistoryRollbackView({
  username,
  initialSurveyId = null,
}: HistoryRollbackViewProps) {
  const [entries, setEntries] = useState<VersionHistoryEntry[]>([]);
  const [surveyFilter, setSurveyFilter] = useState(
    initialSurveyId ? String(initialSurveyId) : ""
  );
  const [interviewFilter, setInterviewFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<RollbackResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await qcApi.listHistory(username, {
        survey_id: surveyFilter ? Number(surveyFilter) : undefined,
        interview_id: interviewFilter ? Number(interviewFilter) : undefined,
      });
      setEntries(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur de chargement");
    } finally {
      setLoading(false);
    }
  }, [interviewFilter, surveyFilter, username]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const pushGroups = useMemo(() => {
    const map = new Map<
      string,
      { push_group_id: string; count: number; survey_id: number; applied_by: string; applied_at: string }
    >();
    for (const e of entries) {
      if (e.action_type !== "PUSH_CORRECTION") continue;
      const existing = map.get(e.push_group_id);
      if (existing) {
        existing.count += 1;
      } else {
        map.set(e.push_group_id, {
          push_group_id: e.push_group_id,
          count: 1,
          survey_id: e.survey_id,
          applied_by: e.applied_by,
          applied_at: e.applied_at,
        });
      }
    }
    return Array.from(map.values());
  }, [entries]);

  const runRollback = async (action: () => Promise<RollbackResult>) => {
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await action();
      setFeedback(res);
      await loadHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec du rollback");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="grid gap-4 lg:grid-cols-12">
        <section className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-5 shadow-xl lg:col-span-6">
          <h2 className="text-sm font-semibold text-white">
            Filtrer l&apos;historique SQL &amp; Rollback Niveau 2 (Interview)
          </h2>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-zinc-400">
                Survey ID
              </label>
              <input
                type="number"
                value={surveyFilter}
                onChange={(e) => setSurveyFilter(e.target.value)}
                placeholder="ex. 109"
                className="w-28 rounded-xl border border-white/15 bg-white/[0.06] px-3 py-1.5 text-sm text-white placeholder-zinc-500 focus:border-indigo-400/60 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-zinc-400">
                Interview ID
              </label>
              <input
                type="number"
                value={interviewFilter}
                onChange={(e) => setInterviewFilter(e.target.value)}
                placeholder="ex. 1001"
                className="w-32 rounded-xl border border-white/15 bg-white/[0.06] px-3 py-1.5 text-sm text-white placeholder-zinc-500 focus:border-indigo-400/60 focus:outline-none"
              />
            </div>
            <button
              type="button"
              onClick={() => void loadHistory()}
              className="inline-flex items-center gap-1.5 rounded-full bg-white/15 px-4 py-2 text-xs font-semibold text-white ring-1 ring-white/20 hover:bg-white/25"
            >
              <Search className="h-3.5 w-3.5" />
              Filtrer
            </button>
            {surveyFilter && interviewFilter && (
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void runRollback(() =>
                    qcApi.rollbackInterview(
                      username,
                      Number(surveyFilter),
                      Number(interviewFilter),
                      "original"
                    )
                  )
                }
                className="inline-flex items-center gap-1.5 rounded-full border border-orange-400/30 bg-orange-500/20 px-4 py-2 text-xs font-semibold text-orange-200 hover:bg-orange-500/30"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Niveau 2 : Restaurer interview #{interviewFilter} (v0)
              </button>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-5 shadow-xl lg:col-span-6">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-white">
            <Layers className="h-4 w-4 text-[#8f9eff]" />
            Rollback Niveau 3 : Lots d&apos;envoi groupés (Push Group)
          </h2>
          {pushGroups.length === 0 ? (
            <p className="mt-2 text-xs text-zinc-400">
              Aucun lot poussé vers Askia SQL pour ces filtres.
            </p>
          ) : (
            <div className="mt-2 max-h-28 space-y-1.5 overflow-y-auto pr-1">
              {pushGroups.map((pg) => (
                <div
                  key={pg.push_group_id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-xs"
                >
                  <div className="text-zinc-300">
                    <span className="font-mono font-semibold text-white">
                      {pg.push_group_id.slice(0, 8)}…
                    </span>{" "}
                    • Étude #{pg.survey_id} • {pg.count} cellule(s) • par{" "}
                    <strong className="text-white">{pg.applied_by}</strong>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void runRollback(() =>
                        qcApi.rollbackPushGroup(username, pg.push_group_id)
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-full bg-rose-500/25 px-3 py-1 text-[11px] font-semibold text-rose-200 ring-1 ring-rose-400/40 hover:bg-rose-500/40"
                  >
                    <RotateCcw className="h-3 w-3" />
                    Annuler ce lot
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/15 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {feedback && (
        <div
          className={`rounded-2xl border p-4 text-sm ${
            feedback.success
              ? "border-emerald-400/30 bg-emerald-500/15 text-emerald-200"
              : "border-rose-400/30 bg-rose-500/15 text-rose-200"
          }`}
        >
          <div className="flex items-center gap-2 font-medium">
            {feedback.success ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            ) : (
              <AlertTriangle className="h-4 w-4" />
            )}
            {feedback.message}
          </div>
          {feedback.askia_sync_reminder && (
            <p className="mt-2 rounded-xl border border-orange-400/30 bg-orange-500/15 px-3 py-1.5 text-xs font-medium text-orange-200">
              {feedback.askia_sync_reminder}
            </p>
          )}
        </div>
      )}

      <div className="overflow-hidden rounded-xl border border-[#2A2F3D] bg-[#181B23] shadow-xl">
        {loading ? (
          <div className="p-8 text-center text-sm text-zinc-400">
            Chargement de qc_version_history...
          </div>
        ) : entries.length === 0 ? (
          <div className="p-8 text-center text-sm text-zinc-400">
            Aucune écriture SQL enregistrée pour le moment.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-white/10 bg-white/[0.04] text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                  <th className="px-4 py-3">Date / Opérateur</th>
                  <th className="px-4 py-3">Cellule Askia</th>
                  <th className="px-4 py-3">Version / Action</th>
                  <th className="px-4 py-3">Évolution (Avant → Après)</th>
                  <th className="px-4 py-3">Rollback Niveau 1 (Cellule)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/10">
                {entries.map((entry) => (
                  <tr key={entry.version_id} className="hover:bg-white/[0.03]">
                    <td className="px-4 py-3 align-top text-xs text-zinc-400">
                      <div className="font-semibold text-white">{entry.applied_by}</div>
                      <div>{new Date(entry.applied_at + "Z").toLocaleString("fr-FR")}</div>
                      <div className="font-mono text-[10px] text-zinc-500">
                        grp: {entry.push_group_id.slice(0, 8)}
                      </div>
                    </td>
                    <td className="px-4 py-3 align-top font-mono text-xs text-zinc-300">
                      <div>
                        Étude #{entry.survey_id} • Int #{entry.interview_id}
                      </div>
                      <div className="text-[11px] text-zinc-400">
                        {entry.target_table}.{entry.question_shortcut}
                        {entry.loop_iteration !== null ? ` [iter ${entry.loop_iteration}]` : ""}
                      </div>
                    </td>
                    <td className="px-4 py-3 align-top text-xs">
                      <span
                        className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                          entry.action_type === "ROLLBACK"
                            ? "border-orange-400/30 bg-orange-500/20 text-orange-200"
                            : entry.action_type === "LOCAL_SIMULATION"
                            ? "border-emerald-400/30 bg-emerald-500/20 text-emerald-200"
                            : "border-indigo-400/30 bg-indigo-500/20 text-[#9aa7ff]"
                        }`}
                      >
                        v{entry.version_number} •{" "}
                        {entry.action_type === "LOCAL_SIMULATION"
                          ? "SIMULATION LOCALE (SERVEUR INTACT)"
                          : entry.action_type}
                      </span>
                    </td>
                    <td className="px-4 py-3 align-top text-xs text-zinc-200">
                      <DiffViewer before={entry.previous_text} after={entry.applied_text} />
                    </td>
                    <td className="px-4 py-3 align-top">
                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void runRollback(() =>
                              qcApi.rollbackCell(username, entry.item_id)
                            )
                          }
                          className="rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs font-medium text-zinc-200 hover:bg-white/15"
                        >
                          Revenir N-1
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void runRollback(() =>
                              qcApi.rollbackCell(username, entry.item_id, 0)
                            )
                          }
                          className="rounded-full border border-orange-400/30 bg-orange-500/20 px-3 py-1 text-xs font-medium text-orange-200 hover:bg-orange-500/30"
                        >
                          Brut v0
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
