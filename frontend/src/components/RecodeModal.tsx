"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import { Modal } from "@/components/Modal";
import { Button } from "@/components/ui";
import type { PrecodedQuestion, QCItem } from "@/lib/types";

/** Pick the right modalities for a precoded answer; saving writes them to Askia. */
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
  const current = item.precoded_code_ids ?? [];
  const unchanged =
    chosen.length === current.length && chosen.every((id) => current.includes(id));
  const tooMany = chosen.length > question.max_responses;

  const toggle = (id: number) => {
    if (single) {
      setChosen([id]);
      return;
    }
    setChosen((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <Modal
      title="Modifier le codage"
      size="lg"
      onClose={onClose}
      description={
        <>
          Verbatim saisi : <span className="font-medium text-ink-900">« {item.raw_text} »</span>
          <br />
          {single
            ? "Une seule modalité possible."
            : `Jusqu'à ${question.max_responses} modalités.`}{" "}
          L&apos;enregistrement écrit le nouveau codage directement dans Askia.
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
            Enregistrer dans Askia
          </Button>
        </>
      }
    >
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
