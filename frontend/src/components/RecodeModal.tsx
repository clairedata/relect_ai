"use client";

import { useState } from "react";
import { Check, Lightbulb } from "lucide-react";
import { Modal } from "@/components/Modal";
import { Button } from "@/components/ui";
import { isAutreCaption, suggestModalities } from "@/lib/coding";
import type { PrecodedQuestion, QCItem } from "@/lib/types";

/**
 * Pick the right modalities for a coded answer: a precoded question (Q12o coded into Q12), or an
 * "Autre, précisez" text that in fact names a modality of its closed question.
 * Saving writes the coding to Askia, or only to the staging database on a read-only study.
 */
export function RecodeModal({
  item,
  question,
  busy,
  onClose,
  onSave,
}: {
  item: QCItem;
  question: PrecodedQuestion;
  busy: boolean;
  onClose: () => void;
  onSave: (codeIds: number[]) => void;
}) {
  const [chosen, setChosen] = useState<number[]>(item.precoded_code_ids ?? []);
  const single = question.max_responses <= 1;
  const isAutre = question.kind === "autre";
  const simulated = Boolean(question.simulated);
  const current = item.precoded_code_ids ?? [];
  const unchanged =
    chosen.length === current.length && chosen.every((id) => current.includes(id));
  const tooMany = chosen.length > question.max_responses;
  const suggestions = isAutre ? suggestModalities(item.raw_text, question.options) : [];
  const autreIds = question.options.filter((o) => isAutreCaption(o.caption)).map((o) => o.id);

  const toggle = (id: number) => {
    if (single) {
      setChosen([id]);
      return;
    }
    setChosen((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  /** "Autre" text that names a modality: that modality replaces "Autre", the rest is kept. */
  const replaceAutreWith = (id: number) => {
    if (single) {
      setChosen([id]);
      return;
    }
    setChosen((prev) => [...prev.filter((x) => !autreIds.includes(x) && x !== id), id]);
  };

  return (
    <Modal
      title={isAutre ? "Recoder la réponse « Autre »" : "Modifier le codage"}
      size="lg"
      onClose={onClose}
      description={
        <>
          {isAutre ? "Texte saisi dans « Autre, précisez » : " : "Verbatim saisi : "}
          <span className="font-medium text-ink-900">« {item.raw_text} »</span>
          <br />
          {isAutre &&
            "Si ce texte correspond à une modalité de la liste, cochez-la à la place de « Autre ». Le texte saisi n'est pas modifié. "}
          {single
            ? "Une seule modalité possible."
            : `Jusqu'à ${question.max_responses} modalités.`}{" "}
          {simulated ? (
            <span className="font-medium text-amber-700">
              Étude en lecture seule : simulation, le nouveau codage est enregistré dans la base
              tampon uniquement, Askia n&apos;est pas modifié.
            </span>
          ) : (
            "L'enregistrement écrit le nouveau codage directement dans Askia."
          )}
        </>
      }
      footer={
        <>
          {tooMany && (
            <span className="mr-auto text-xs text-red-600">
              Maximum {question.max_responses} modalité(s).
            </span>
          )}
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Annuler
          </Button>
          <Button
            variant="primary"
            disabled={busy || chosen.length === 0 || unchanged || tooMany}
            onClick={() => onSave(chosen)}
          >
            {simulated ? "Enregistrer (simulation)" : "Enregistrer dans Askia"}
          </Button>
        </>
      }
    >
      {suggestions.length > 0 && (
        <div className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <div className="flex items-center gap-1.5 font-medium">
            <Lightbulb className="h-4 w-4" /> Le texte semble correspondre à :
          </div>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {suggestions.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => replaceAutreWith(s.id)}
                className="rounded-md border border-amber-300 bg-white px-2 py-1 text-xs font-medium hover:bg-amber-100"
                title="Remplacer « Autre » par cette modalité"
              >
                {s.caption}
              </button>
            ))}
          </div>
        </div>
      )}
      <ul className="space-y-1">
        {question.options.map((opt) => {
          const checked = chosen.includes(opt.id);
          const wasCoded = current.includes(opt.id);
          return (
            <li key={opt.id}>
              <button
                type="button"
                onClick={() => toggle(opt.id)}
                className={`flex w-full items-center gap-3 rounded-md border px-3 py-2 text-left text-sm transition ${
                  checked
                    ? "border-brand-500 bg-brand-50 text-ink-900"
                    : "border-line bg-white text-ink-700 hover:bg-surface-50"
                }`}
              >
                <span
                  className={`flex h-4 w-4 shrink-0 items-center justify-center border ${
                    single ? "rounded-full" : "rounded"
                  } ${checked ? "border-brand-600 bg-brand-600 text-white" : "border-ink-400"}`}
                >
                  {checked && <Check className="h-3 w-3" strokeWidth={3} />}
                </span>
                <span className="flex-1">{opt.caption}</span>
                {wasCoded && <span className="text-xs text-ink-500">codé actuellement</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </Modal>
  );
}
