"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRight, CheckSquare, Play, RefreshCw, ShieldCheck, Sparkles, Square } from "lucide-react";
import { qcApi } from "@/lib/api";
import type { Batch, OpenQuestion, Survey } from "@/lib/types";

interface BatchLauncherProps {
  username: string;
  currentBatch: Batch | null;
  totalBatchCount: number;
  onBatchCreated: (batch: Batch) => void;
  onOpenReview: (batchId: number) => void;
  onOpenAllBatches: () => void;
  onRefreshBatches: () => Promise<void>;
}

const STATUS_BADGE: Record<Batch["status"], string> = {
  EXTRACTING: "border-white/10 bg-white/10 text-zinc-200",
  ANALYZING_AI: "border-indigo-400/30 bg-indigo-500/20 text-[#9aa7ff] animate-pulse",
  READY_FOR_REVIEW: "border-orange-400/30 bg-orange-500/20 text-orange-300",
  COMPLETED: "border-emerald-400/30 bg-emerald-500/20 text-emerald-300",
};

export function BatchLauncher({
  username,
  currentBatch,
  totalBatchCount,
  onBatchCreated,
  onOpenReview,
  onOpenAllBatches,
  onRefreshBatches,
}: BatchLauncherProps) {
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [selectedSurveyId, setSelectedSurveyId] = useState<number | null>(null);
  const [questions, setQuestions] = useState<OpenQuestion[]>([]);
  const [questionFilter, setQuestionFilter] = useState<"entered" | "with_list" | "all">("entered");
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [loadingSurveys, setLoadingSurveys] = useState(true);
  const [loadingQuestions, setLoadingQuestions] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const customPromptRef = useRef<HTMLTextAreaElement | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoadingSurveys(true);
    qcApi
      .listSurveys(username)
      .then((list) => {
        if (cancelled) return;
        setSurveys(list);
        if (list.length > 0) {
          setSelectedSurveyId((prev) => prev ?? list[0].survey_id);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Erreur de chargement");
      })
      .finally(() => {
        if (!cancelled) setLoadingSurveys(false);
      });
    return () => {
      cancelled = true;
    };
  }, [username]);

  useEffect(() => {
    if (selectedSurveyId === null) return;
    let cancelled = false;
    setLoadingQuestions(true);
    setError(null);
    qcApi
      .listOpenQuestions(username, selectedSurveyId, true)
      .then((qs) => {
        if (cancelled) return;
        setQuestions(qs.filter((q) => !q.is_seed));
        setSelectedKeys(
          new Set(
            qs
              .filter(
                (q) =>
                  !q.is_seed &&
                  ((!q.is_hidden && !q.is_list_field) || q.is_autre_precisez)
              )
              .map((q) => `${q.table_name}::${q.column_name}`)
          )
        );
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Erreur de chargement");
      })
      .finally(() => {
        if (!cancelled) setLoadingQuestions(false);
      });
    return () => {
      cancelled = true;
    };
  }, [username, selectedSurveyId]);

  const toggleKey = (key: string) => {
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const handleLaunch = async () => {
    if (selectedSurveyId === null) return;
    const chosen = questions.filter((q) =>
      selectedKeys.has(`${q.table_name}::${q.column_name}`)
    );
    if (chosen.length === 0) {
      setError("Sélectionnez au moins une question ouverte à contrôler.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const trimmedPrompt = (customPromptRef.current?.value ?? "").trim();
      if (trimmedPrompt) {
        window.localStorage.setItem(`askia_qc_prompt_${selectedSurveyId}`, trimmedPrompt);
      }
      const created = await qcApi.createBatch(username, {
        survey_id: selectedSurveyId,
        questions: chosen,
        run_ai_sync: false,
        custom_prompt: trimmedPrompt || null,
      });
      onBatchCreated(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec d'extraction");
    } finally {
      setSubmitting(false);
    }
  };

  const visibleQuestions = questions.filter((q) => {
    if (q.is_seed) return false;
    if (questionFilter === "entered") {
      return (!q.is_hidden && !q.is_list_field) || q.is_autre_precisez;
    }
    if (questionFilter === "with_list") {
      return !q.is_hidden || q.is_autre_precisez;
    }
    return true;
  });

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left card: Extraction configurator */}
      <section className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-5 shadow-xl lg:col-span-5">
        <div className="mb-4">
          <h2 className="text-base font-semibold text-white">
            Nouvelle extraction AskiaField
          </h2>
          <p className="mt-0.5 text-xs text-zinc-400">
            Lecture stricte <code className="rounded bg-white/10 px-1.5 py-0.5 text-zinc-200">Completed = 1</code> • Questions ouvertes uniquement
          </p>
        </div>

        {error && (
          <div className="mb-4 rounded-xl border border-rose-500/30 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        <div className="mb-4">
          <label className="mb-1.5 block text-xs font-medium text-zinc-300">
            Étude Askia ([CCA].[dbo].[Surveys])
          </label>
          <select
            disabled={loadingSurveys}
            value={selectedSurveyId ?? ""}
            onChange={(e) => setSelectedSurveyId(Number(e.target.value))}
            className="w-full rounded-xl border border-white/15 bg-[#1b1f1e] px-3 py-2.5 text-sm text-white focus:border-indigo-400/60 focus:outline-none"
          >
            {surveys.map((s) => (
              <option key={s.survey_id} value={s.survey_id} className="bg-zinc-900 text-white">
                #{s.survey_id} — {s.name}
              </option>
            ))}
          </select>
        </div>

        <div className="mb-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-zinc-300">
              Questions ouvertes ({visibleQuestions.length} / {questions.length})
            </span>
            <button
              type="button"
              onClick={() => {
                const visibleKeys = visibleQuestions.map((q) => `${q.table_name}::${q.column_name}`);
                const allSelected = visibleKeys.every((k) => selectedKeys.has(k));
                setSelectedKeys(allSelected ? new Set() : new Set(visibleKeys));
              }}
              className="text-xs font-medium text-[#9aa7ff] hover:text-white"
            >
              Tout (dé)cocher
            </button>
          </div>

          <div className="mb-2.5 flex flex-wrap gap-1 rounded-full border border-white/10 bg-white/[0.04] p-1 text-[11px] font-medium">
            <button
              type="button"
              onClick={() => setQuestionFilter("entered")}
              className={`rounded-full px-2.5 py-1 transition ${
                questionFilter === "entered"
                  ? "bg-white/15 text-white shadow-xs"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              Saisies (+ Autres_précisez)
            </button>
            <button
              type="button"
              onClick={() => setQuestionFilter("with_list")}
              className={`rounded-full px-2.5 py-1 transition ${
                questionFilter === "with_list"
                  ? "bg-white/15 text-white shadow-xs"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              + Champs fiche
            </button>
            <button
              type="button"
              onClick={() => setQuestionFilter("all")}
              className={`rounded-full px-2.5 py-1 transition ${
                questionFilter === "all"
                  ? "bg-white/15 text-white shadow-xs"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              Toutes
            </button>
          </div>

          {loadingQuestions ? (
            <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 text-center text-xs text-zinc-400">
              Inspection du schéma Askia...
            </div>
          ) : (
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
              {visibleQuestions.map((q) => {
                const key = `${q.table_name}::${q.column_name}`;
                const checked = selectedKeys.has(key);
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => toggleKey(key)}
                    className={`flex w-full items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                      checked
                        ? "border-indigo-400/50 bg-indigo-500/15"
                        : "border-white/10 bg-white/[0.03] hover:bg-white/[0.06]"
                    }`}
                  >
                    {checked ? (
                      <CheckSquare className="mt-0.5 h-4 w-4 shrink-0 text-[#9aa7ff]" />
                    ) : (
                      <Square className="mt-0.5 h-4 w-4 shrink-0 text-zinc-500" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm font-semibold text-white">
                          {q.shortcut || q.column_name}
                        </span>
                        {q.is_seed && (
                          <span className="rounded-full bg-indigo-500/25 px-2 py-0.5 text-[10px] font-semibold text-[#a8b3ff]">
                            SEED
                          </span>
                        )}
                        {q.is_autre_precisez && (
                          <span className="rounded-full bg-fuchsia-500/25 px-2 py-0.5 text-[10px] font-semibold text-fuchsia-300">
                            Autres_précisez
                          </span>
                        )}
                        {q.is_list_field && (
                          <span className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] font-semibold text-zinc-300">
                            Fiche
                          </span>
                        )}
                        {q.is_hidden && !q.is_seed && !q.is_autre_precisez && (
                          <span className="rounded-full bg-orange-500/20 px-2 py-0.5 text-[10px] font-semibold text-orange-300">
                            Masquée
                          </span>
                        )}
                        <span className="rounded bg-white/5 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">
                          {q.column_name}
                        </span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-xs text-zinc-400">
                        {q.question_label}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="mb-4">
          <label className="mb-1.5 block text-xs font-medium text-zinc-300">
            Consignes / Prompt IA pour cette étude (optionnel)
          </label>
          <textarea
            ref={customPromptRef}
            rows={2}
            defaultValue=""
            placeholder="Ex: Ne pas signaler les numéros de téléphone / codes postaux ; ignorer le suffixe // CT ; conserver les sigles..."
            className="w-full rounded-xl border border-white/15 bg-[#1b1f1e] px-3 py-2 text-xs text-white placeholder-zinc-500 focus:border-indigo-400/60 focus:outline-none"
          />
        </div>

        <button
          type="button"
          disabled={submitting || selectedKeys.size === 0}
          onClick={handleLaunch}
          className="flex w-full items-center justify-center gap-2 rounded-full bg-white/15 px-5 py-3 text-sm font-semibold text-white ring-1 ring-white/20 transition hover:bg-white/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Sparkles className="h-4 w-4 text-[#9aa7ff]" />
          {submitting
            ? "Extraction en cours..."
            : `Extraire & lancer l'analyse IA (${selectedKeys.size} question${
                selectedKeys.size > 1 ? "s" : ""
              })`}
        </button>
      </section>

      {/* Right card: Current Batch */}
      <section className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-6 shadow-xl lg:col-span-7">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-fuchsia-400" />
            <h2 className="text-base font-semibold text-white">
              Statistiques • Lot en cours
            </h2>
          </div>
          <div className="flex items-center gap-2">
            {totalBatchCount > 1 && (
              <button
                type="button"
                onClick={onOpenAllBatches}
                className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:bg-white/15"
              >
                Voir les {totalBatchCount} lots
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}
            <button
              type="button"
              onClick={() => void onRefreshBatches()}
              className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:bg-white/15"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Actualiser
            </button>
          </div>
        </div>

        {!currentBatch ? (
          <div className="rounded-2xl border border-dashed border-white/15 bg-white/[0.02] p-10 text-center">
            <Play className="mx-auto mb-2 h-6 w-6 text-zinc-400" />
            <p className="text-sm font-medium text-zinc-200">Aucun lot extrait pour le moment</p>
            <p className="mt-1 text-xs text-zinc-400">
              Sélectionnez une étude à gauche pour extraire les interviews terminées (`Completed = 1`).
            </p>
          </div>
        ) : (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 pb-5">
              <div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <span className="text-lg font-semibold text-white">
                    Lot #{currentBatch.batch_id} — {currentBatch.survey_name}
                  </span>
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                      STATUS_BADGE[currentBatch.status]
                    }`}
                  >
                    {currentBatch.status}
                  </span>
                </div>
                <p className="mt-1 text-xs text-zinc-400">
                  Étude #{currentBatch.survey_id} • Créé par{" "}
                  <strong className="text-zinc-200">{currentBatch.created_by}</strong> •{" "}
                  {new Date(currentBatch.created_at + "Z").toLocaleString("fr-FR")}
                </p>
              </div>

              <button
                type="button"
                onClick={() => onOpenReview(currentBatch.batch_id)}
                className="inline-flex items-center gap-2 rounded-full bg-white/15 px-5 py-2.5 text-xs font-semibold text-white ring-1 ring-white/20 transition hover:bg-white/25"
              >
                Ouvrir la relecture
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>

            {/* Big Brave-style KPI numbers */}
            <div className="grid grid-cols-2 gap-6 sm:grid-cols-4">
              <div>
                <div className="text-3xl font-bold tracking-tight text-[#ff6b3d]">
                  {currentBatch.stats.semantic_anomaly + currentBatch.stats.ortho_fix}
                </div>
                <div className="mt-1 text-xs text-zinc-400">
                  Fautes &amp; anomalies détectées
                </div>
              </div>
              <div>
                <div className="text-3xl font-bold tracking-tight text-[#8f9eff]">
                  {currentBatch.stats.incoherent_interviews ?? 0}
                </div>
                <div className="mt-1 text-xs text-zinc-400">
                  Alertes cohérence globale
                </div>
              </div>
              <div>
                <div className="text-3xl font-bold tracking-tight text-white">
                  {currentBatch.stats.total}
                </div>
                <div className="mt-1 text-xs text-zinc-400">
                  Cellules extraites
                </div>
              </div>
              <div>
                <div className="text-3xl font-bold tracking-tight text-emerald-400">
                  {currentBatch.stats.approved + currentBatch.stats.pushed}
                </div>
                <div className="mt-1 text-xs text-zinc-400">
                  Validées / Poussées
                </div>
              </div>
            </div>

            {/* Detailed pill breakdown */}
            <div className="grid grid-cols-3 gap-2.5 sm:grid-cols-6">
              <StatPill label="Anomalies" value={currentBatch.stats.semantic_anomaly} tone="orange" />
              {(currentBatch.stats.ai_error ?? 0) > 0 && (
                <StatPill label="Erreurs IA" value={currentBatch.stats.ai_error ?? 0} tone="orange" />
              )}
              <StatPill label="Ortho Fix" value={currentBatch.stats.ortho_fix} tone="indigo" />
              <StatPill label="Propres" value={currentBatch.stats.clean} tone="emerald" />
              <StatPill label="Validés" value={currentBatch.stats.approved} tone="white" />
              <StatPill label="Ignorés" value={currentBatch.stats.rejected} tone="muted" />
              <StatPill label="Poussés SQL" value={currentBatch.stats.pushed} tone="emerald" />
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function StatPill({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: "orange" | "indigo" | "emerald" | "white" | "muted";
}) {
  const styles: Record<typeof tone, string> = {
    orange: "border-orange-400/20 bg-orange-500/10 text-orange-300",
    indigo: "border-indigo-400/20 bg-indigo-500/10 text-[#9aa7ff]",
    emerald: "border-emerald-400/20 bg-emerald-500/10 text-emerald-300",
    white: "border-white/15 bg-white/[0.06] text-white",
    muted: "border-white/10 bg-white/[0.03] text-zinc-400",
  };
  return (
    <div className={`rounded-xl border px-2.5 py-2 text-center ${styles[tone]}`}>
      <div className="text-base font-bold">{value}</div>
      <div className="text-[10px] font-medium uppercase tracking-wide opacity-80">{label}</div>
    </div>
  );
}
