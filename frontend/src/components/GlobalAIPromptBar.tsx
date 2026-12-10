"use client";

import { memo, useEffect, useState } from "react";
import { Loader2, RefreshCw, Send, SlidersHorizontal, Sparkles } from "lucide-react";
import type { MatrixColumn } from "@/lib/types";

export type PromptTargetScope = "ALL" | "QUESTION" | "INTERVIEW";

interface GlobalAIPromptBarProps {
  surveyId: number | null;
  isDemoMode: boolean;
  busy: boolean;
  aiCommandRunning: boolean;
  promptScope: PromptTargetScope;
  promptColumnKey: string;
  onChangeTarget: (scope: PromptTargetScope, columnKey: string) => void;
  controllableColumns: MatrixColumn[];
  activeInterviewLabel: string | null;
  inputRef: React.RefObject<HTMLInputElement | null>;
  onRunGlobalCommand: (instruction: string) => Promise<boolean>;
  onReanalyzeWithPrompt: (studyPrompt: string) => Promise<boolean>;
}

export const GlobalAIPromptBar = memo(function GlobalAIPromptBar({
  surveyId,
  isDemoMode,
  busy,
  aiCommandRunning,
  promptScope,
  promptColumnKey,
  onChangeTarget,
  controllableColumns,
  activeInterviewLabel,
  inputRef,
  onRunGlobalCommand,
  onReanalyzeWithPrompt,
}: GlobalAIPromptBarProps) {
  const [promptInstruction, setPromptInstruction] = useState("");
  const [showStudyPrompt, setShowStudyPrompt] = useState(false);
  const [studyPrompt, setStudyPrompt] = useState("");

  useEffect(() => {
    if (surveyId === null) {
      setStudyPrompt("");
      return;
    }
    const saved = window.localStorage.getItem(`askia_qc_prompt_${surveyId}`);
    setStudyPrompt(saved ?? "");
  }, [surveyId]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const instr = promptInstruction.trim();
    if (instr.length < 3 || aiCommandRunning || busy) return;
    const ok = await onRunGlobalCommand(instr);
    if (ok) {
      setPromptInstruction("");
    }
  };

  const handleApplyStudyPrompt = async () => {
    const ok = await onReanalyzeWithPrompt(studyPrompt);
    if (ok) {
      setShowStudyPrompt(false);
    }
  };

  const canSend = !busy && !aiCommandRunning && promptInstruction.trim().length >= 3;

  return (
    <>
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="flex flex-wrap items-center gap-2 rounded-xl border border-indigo-500/60 bg-[#181B23] px-3 py-2 shadow-[0_0_24px_rgba(99,102,241,0.12)]"
      >
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-gray-400">Cible :</span>
          <select
            value={promptScope === "QUESTION" ? promptColumnKey : promptScope}
            onChange={(e) => {
              const val = e.target.value;
              if (val === "ALL") {
                onChangeTarget("ALL", "");
              } else if (val === "INTERVIEW") {
                onChangeTarget("INTERVIEW", "");
              } else {
                onChangeTarget("QUESTION", val);
              }
            }}
            className="rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-2.5 py-1.5 text-xs font-medium text-gray-200 focus:border-[#6366F1] focus:outline-none"
          >
            <option value="ALL">[Toutes les questions]</option>
            {activeInterviewLabel && (
              <option value="INTERVIEW">[Interview active : {activeInterviewLabel}]</option>
            )}
            {controllableColumns.map((col) => (
              <option key={col.column_key} value={col.column_key}>
                [{col.shortcut}]
              </option>
            ))}
          </select>
        </div>

        <button
          type="submit"
          disabled={!canSend}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-gradient-to-r from-[#7C3AED] to-[#6366F1] px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:brightness-110 disabled:opacity-60"
        >
          {aiCommandRunning ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          Demander une modif globale à l&apos;IA (Interview / Étude)
        </button>

        <input
          ref={inputRef}
          type="text"
          value={promptInstruction}
          disabled={aiCommandRunning}
          onChange={(e) => setPromptInstruction(e.target.value)}
          placeholder="Ex: Recoder tous les synonymes de livraison lente en Code 3..."
          className="min-w-[240px] flex-1 rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-3 py-1.5 text-xs text-gray-100 placeholder-gray-500 focus:border-[#6366F1] focus:outline-none disabled:opacity-60"
        />

        <button
          type="submit"
          disabled={!canSend}
          className="inline-flex items-center gap-1 rounded-lg border border-[#2A2F3D] bg-[#232734] px-3 py-1.5 text-xs font-semibold text-gray-200 hover:border-[#6366F1] hover:text-white disabled:opacity-40"
        >
          {aiCommandRunning ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Send className="h-3.5 w-3.5" />
          )}
          {aiCommandRunning ? "Traitement..." : "Envoyer"}
        </button>

        {!isDemoMode && (
          <button
            type="button"
            onClick={() => setShowStudyPrompt((v) => !v)}
            title="Définir des consignes IA permanentes pour la ré-analyse du lot (ex: champs téléphone valides)"
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
              showStudyPrompt || studyPrompt.trim()
                ? "border-indigo-400/60 bg-indigo-500/20 text-indigo-200"
                : "border-[#2A2F3D] bg-[#0F1117] text-gray-300 hover:border-[#6366F1] hover:text-white"
            }`}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            Consignes IA{studyPrompt.trim() ? " •" : ""}
          </button>
        )}
      </form>

      {showStudyPrompt && !isDemoMode && (
        <div className="rounded-xl border border-indigo-500/50 bg-[#181B23] p-3 text-xs shadow-lg">
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-white">
              Consignes / Prompt d&apos;analyse IA pour cette étude (appliqué lors de la ré-analyse)
            </span>
            <span className="text-[11px] text-gray-400">
              Ex : &quot;Les numéros de téléphone à 10 chiffres sont valides (CLEAN) ; conserver // CT&quot;
            </span>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row">
            <textarea
              rows={2}
              value={studyPrompt}
              onChange={(e) => setStudyPrompt(e.target.value)}
              placeholder="Saisissez vos règles métier pour affiner la détection IA (ex: Ne pas signaler les téléphones, codes postaux, noms propres ; ne pas corriger les sigles)..."
              className="flex-1 rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-3 py-2 text-xs text-gray-100 placeholder-gray-500 focus:border-[#6366F1] focus:outline-none"
            />
            <div className="flex shrink-0 flex-col gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleApplyStudyPrompt()}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-gradient-to-r from-[#7C3AED] to-[#6366F1] px-3.5 py-2 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                Appliquer &amp; Relancer l&apos;analyse IA
              </button>
              <button
                type="button"
                onClick={() => setShowStudyPrompt(false)}
                className="rounded-lg border border-[#2A2F3D] bg-[#232734] px-3 py-1 text-[11px] text-gray-300 hover:text-white"
              >
                Fermer
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
});
