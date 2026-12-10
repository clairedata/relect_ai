"use client";

import { useEffect, useState } from "react";
import { qcApi } from "@/lib/api";
import type { AiInstructions } from "@/lib/types";
import { Banner, Button, formatDate, textareaClass } from "@/components/ui";
import { Modal } from "@/components/Modal";

export function AiInstructionsModal({
  canEdit,
  onClose,
}: {
  canEdit: boolean;
  onClose: () => void;
}) {
  const [data, setData] = useState<AiInstructions | null>(null);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    qcApi
      .getAiInstructions()
      .then((d) => {
        setData(d);
        setText(d.text);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Chargement impossible"));
  }, []);

  const maxLength = data?.max_length ?? 4000;
  const dirty = data !== null && text.trim() !== data.text;

  const save = async () => {
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const d = await qcApi.saveAiInstructions(text);
      setData(d);
      setText(d.text);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Enregistrement impossible");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      size="lg"
      title="Instructions IA permanentes"
      description="Appliquées à chaque analyse et à chaque instruction IA, pour toutes les études et tous les relecteurs."
      onClose={onClose}
      footer={
        canEdit ? (
          <>
            <Button variant="ghost" onClick={onClose}>
              Fermer
            </Button>
            <Button variant="primary" loading={saving} disabled={!dirty} onClick={() => void save()}>
              Enregistrer
            </Button>
          </>
        ) : (
          <Button onClick={onClose}>Fermer</Button>
        )
      }
    >
      <div className="space-y-3">
        {error && <Banner tone="error">{error}</Banner>}
        {saved && !dirty && (
          <Banner tone="success">
            Instructions enregistrées : elles s&apos;appliqueront aux prochaines analyses.
          </Banner>
        )}
        <textarea
          rows={10}
          value={text}
          readOnly={!canEdit}
          maxLength={maxLength}
          onChange={(e) => {
            setText(e.target.value);
            setSaved(false);
          }}
          placeholder={
            "Ex. :\n- Ne jamais corriger les sigles et noms de marque (SNCF, EDF…)\n" +
            "- Les numéros de téléphone et codes postaux sont des réponses valides\n" +
            "- Conserver le tutoiement / vouvoiement du répondant"
          }
          className={`${textareaClass} font-mono text-[13px] ${canEdit ? "" : "bg-surface-50"}`}
        />
        <div className="flex flex-wrap justify-between gap-2 text-xs text-ink-500">
          <span>
            {data?.updated_by && data.updated_at
              ? `Modifiées par ${data.updated_by} le ${formatDate(data.updated_at)}`
              : "Aucune instruction enregistrée"}
          </span>
          <span className="tabular-nums">
            {text.length} / {maxLength}
          </span>
        </div>
        {!canEdit && (
          <p className="text-xs text-ink-500">Seul un administrateur peut modifier ces instructions.</p>
        )}
        <p className="text-xs text-ink-500">
          Les consignes propres à une étude (bouton « Consignes » de l&apos;écran de relecture)
          s&apos;ajoutent à ces règles. Les lots déjà analysés ne changent pas : utilisez « Relancer
          l&apos;analyse » pour les appliquer.
        </p>
      </div>
    </Modal>
  );
}
