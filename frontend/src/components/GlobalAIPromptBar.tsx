"use client";

import { memo, useEffect, useState } from "react";
import { RefreshCw, SlidersHorizontal, Sparkles, WandSparkles } from "lucide-react";
import type { MatrixColumn } from "@/lib/types";
import { Button, inputClass, textareaClass } from "@/components/ui";

export type PromptTargetScope = "ALL" | "QUESTION" | "INTERVIEW";

interface GlobalAIPromptBarProps {
  surveyId: number | null;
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
  onApplySaisieInstructions: () => Promise<boolean>;
}

/** Isolated component: typing here never re-renders the review table. */
export const GlobalAIPromptBar = memo(function GlobalAIPromptBar({
  surveyId,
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
  onApplySaisieInstructions,
}: GlobalAIPromptBarProps) {
  const [instruction, setInstruction] = useState("");
  const [showStudyPrompt, setShowStudyPrompt] = useState(false);
  const [studyPrompt, setStudyPrompt] = useState("");

  useEffect(() => {
    setStudyPrompt(
      surveyId === null ? "" : window.localStorage.getItem(`askia_qc_prompt_${surveyId}`) ?? ""
    );
  }, [surveyId]);

  const canSend = !busy && !aiCommandRunning && instruction.trim().length >= 3;
  const hasStudyPrompt = studyPrompt.trim().length > 0;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSend) return;
    if (await onRunGlobalCommand(instruction.trim())) setInstruction("");
  };

  return (
    <div className="space-y-3">
      <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-2 text-sm font-medium text-ink-700">
          <Sparkles className="h-4 w-4 text-brand-600" />
          Instruction IA
        </div>
        <select
          aria-label="Réponses concernées par l'instruction"
          value={promptScope === "QUESTION" ? promptColumnKey : promptScope}
          onChange={(e) => {
            const val = e.target.value;
            if (val === "ALL" || val === "INTERVIEW") onChangeTarget(val, "");
            else onChangeTarget("QUESTION", val);
          }}
          className={`${inputClass} w-auto max-w-56`}
        >
          <option value="ALL">Toutes les questions</option>
          {activeInterviewLabel && <option value="INTERVIEW">{activeInterviewLabel}</option>}
          {controllableColumns.map((col) => (
            <option key={col.column_key} value={col.column_key}>
              {col.shortcut}
            </option>
          ))}
        </select>
        <input
          ref={inputRef}
          value={instruction}
          disabled={aiCommandRunning}
          onChange={(e) => setInstruction(e.target.value)}
          placeholder="Ex. : remplacer « RAS » par « Rien à signaler » ; recoder les synonymes de livraison lente…"
          className={`${inputClass} min-w-64 flex-1`}
        />
        <Button type="submit" variant="primary" disabled={!canSend} loading={aiCommandRunning}>
          Appliquer
        </Button>
        <Button
          variant="secondary"
          icon={<WandSparkles className="h-4 w-4 text-brand-600" />}
          disabled={busy || aiCommandRunning}
          onClick={() => void onApplySaisieInstructions()}
          title="Applique la section « Instructions de saisie » des Instructions IA aux réponses non relues (selon la cible choisie)"
        >
          Instructions de saisie
        </Button>
        <Button
          variant={hasStudyPrompt ? "secondary" : "ghost"}
          icon={<SlidersHorizontal className="h-4 w-4" />}
          onClick={() => setShowStudyPrompt((v) => !v)}
          aria-expanded={showStudyPrompt}
          title="Règles permanentes appliquées à chaque analyse de cette étude"
        >
          Consignes{hasStudyPrompt ? " (actives)" : ""}
        </Button>
      </form>
      <p className="text-xs text-ink-500">
        L&apos;instruction ne modifie que les réponses non relues ; les nouvelles propositions restent à
        valider.
      </p>

      {showStudyPrompt && (
        <div className="rounded-md border border-line bg-surface-50 p-3">
          <label className="mb-1.5 block text-xs font-medium text-ink-700" htmlFor="study-prompt">
            Consignes d&apos;analyse pour cette étude
          </label>
          <textarea
            id="study-prompt"
            rows={3}
            value={studyPrompt}
            onChange={(e) => setStudyPrompt(e.target.value)}
            placeholder="Ex. : ne pas signaler les téléphones, codes postaux et noms propres ; ne pas corriger les sigles."
            className={textareaClass}
          />
          <div className="mt-2 flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setShowStudyPrompt(false)}>
              Fermer
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={busy}
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() =>
                void onReanalyzeWithPrompt(studyPrompt).then((ok) => ok && setShowStudyPrompt(false))
              }
            >
              Enregistrer et relancer l&apos;analyse
            </Button>
          </div>
        </div>
      )}
    </div>
  );
});
