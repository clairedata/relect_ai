"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { History, RotateCcw, Search } from "lucide-react";
import { DiffViewer } from "@/components/DiffViewer";
import { qcApi } from "@/lib/api";
import type { RollbackResult, VersionHistoryEntry } from "@/lib/types";
import {
  Badge,
  type BadgeTone,
  Banner,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Field,
  PageHeader,
  formatDate,
  inputClass,
} from "@/components/ui";

interface HistoryRollbackViewProps {
  username: string;
  initialSurveyId?: number | null;
}

const ACTION_LABEL: Record<VersionHistoryEntry["action_type"], { label: string; tone: BadgeTone }> = {
  PUSH_CORRECTION: { label: "Écrit dans Askia", tone: "brand" },
  LOCAL_SIMULATION: { label: "Simulation locale", tone: "neutral" },
  ROLLBACK: { label: "Restauration", tone: "warning" },
};

export function HistoryRollbackView({ username, initialSurveyId = null }: HistoryRollbackViewProps) {
  const [entries, setEntries] = useState<VersionHistoryEntry[]>([]);
  const [surveyFilter, setSurveyFilter] = useState(initialSurveyId ? String(initialSurveyId) : "");
  const [interviewFilter, setInterviewFilter] = useState("");
  const [appliedFilters, setAppliedFilters] = useState({
    survey: initialSurveyId ? String(initialSurveyId) : "",
    interview: "",
  });
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<RollbackResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await qcApi.listHistory(username, {
        survey_id: appliedFilters.survey ? Number(appliedFilters.survey) : undefined,
        interview_id: appliedFilters.interview ? Number(appliedFilters.interview) : undefined,
      });
      setEntries(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur de chargement de l'historique");
    } finally {
      setLoading(false);
    }
  }, [appliedFilters, username]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const pushGroups = useMemo(() => {
    const map = new Map<
      string,
      { id: string; count: number; survey_id: number; applied_by: string; applied_at: string; simulated: boolean }
    >();
    for (const e of entries) {
      if (e.action_type === "ROLLBACK") continue;
      const g = map.get(e.push_group_id);
      if (g) g.count += 1;
      else
        map.set(e.push_group_id, {
          id: e.push_group_id,
          count: 1,
          survey_id: e.survey_id,
          applied_by: e.applied_by,
          applied_at: e.applied_at,
          simulated: e.action_type === "LOCAL_SIMULATION",
        });
    }
    return Array.from(map.values());
  }, [entries]);

  const runRollback = async (confirmText: string, action: () => Promise<RollbackResult>) => {
    if (!window.confirm(confirmText)) return;
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      setFeedback(await action());
      await loadHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec de la restauration");
    } finally {
      setBusy(false);
    }
  };

  const canRestoreInterview = appliedFilters.survey !== "" && appliedFilters.interview !== "";

  return (
    <div>
      <PageHeader
        title="Historique"
        description="Chaque écriture est versionnée : restaurez une cellule, une interview ou un envoi complet."
      />

      <div className="space-y-5">
        <Card>
          <form
            className="flex flex-wrap items-end gap-3 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              setAppliedFilters({ survey: surveyFilter.trim(), interview: interviewFilter.trim() });
            }}
          >
            <div className="w-36">
              <Field label="N° d'étude">
                <input
                  type="number"
                  value={surveyFilter}
                  onChange={(e) => setSurveyFilter(e.target.value)}
                  placeholder="Toutes"
                  className={inputClass}
                />
              </Field>
            </div>
            <div className="w-36">
              <Field label="N° d'interview">
                <input
                  type="number"
                  value={interviewFilter}
                  onChange={(e) => setInterviewFilter(e.target.value)}
                  placeholder="Toutes"
                  className={inputClass}
                />
              </Field>
            </div>
            <Button type="submit" icon={<Search className="h-4 w-4" />}>
              Filtrer
            </Button>
            {canRestoreInterview && (
              <Button
                variant="danger"
                disabled={busy || entries.length === 0}
                icon={<RotateCcw className="h-4 w-4" />}
                onClick={() =>
                  void runRollback(
                    `Restaurer toutes les réponses de l'interview ${appliedFilters.interview} à leur texte d'origine ?`,
                    () =>
                      qcApi.rollbackInterview(
                        username,
                        Number(appliedFilters.survey),
                        Number(appliedFilters.interview),
                        "original"
                      )
                  )
                }
              >
                Restaurer l&apos;interview d&apos;origine
              </Button>
            )}
          </form>
        </Card>

        {error && (
          <Banner tone="error" onClose={() => setError(null)}>
            {error}
          </Banner>
        )}
        {feedback && (
          <Banner tone={feedback.success ? "success" : "error"} onClose={() => setFeedback(null)}>
            <p>{feedback.message}</p>
            {feedback.askia_sync_reminder && (
              <p className="font-medium">{feedback.askia_sync_reminder}</p>
            )}
          </Banner>
        )}

        {pushGroups.length > 0 && (
          <Card>
            <CardHeader
              title="Envois groupés"
              description="Annule en une fois toutes les cellules écrites lors d'un même envoi."
            />
            <ul className="divide-y divide-line">
              {pushGroups.map((pg) => (
                <li key={pg.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-ink-900">
                      {pg.count} cellule{pg.count > 1 ? "s" : ""}
                    </span>
                    <span className="text-ink-500">
                      Étude #{pg.survey_id} · {pg.applied_by} · {formatDate(pg.applied_at)}
                    </span>
                    {pg.simulated && <Badge>Simulation</Badge>}
                  </div>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={busy}
                    icon={<RotateCcw className="h-3.5 w-3.5" />}
                    onClick={() =>
                      void runRollback(
                        `Annuler l'envoi de ${pg.count} cellule(s) du ${formatDate(pg.applied_at)} ?`,
                        () => qcApi.rollbackPushGroup(username, pg.id)
                      )
                    }
                  >
                    Annuler cet envoi
                  </Button>
                </li>
              ))}
            </ul>
          </Card>
        )}

        <Card>
          <CardHeader title="Versions" description={`${entries.length} entrée(s)`} />
          {loading ? (
            <p className="p-8 text-center text-sm text-ink-500">Chargement…</p>
          ) : entries.length === 0 ? (
            <EmptyState
              icon={<History className="h-5 w-5" />}
              title="Aucune écriture enregistrée"
              description="Les corrections envoyées depuis l'écran de relecture apparaîtront ici."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-line bg-surface-50 text-xs text-ink-500">
                    <th className="px-4 py-2.5 font-medium">Date</th>
                    <th className="px-4 py-2.5 font-medium">Réponse</th>
                    <th className="px-4 py-2.5 font-medium">Action</th>
                    <th className="px-4 py-2.5 font-medium">Avant → après</th>
                    <th className="px-4 py-2.5 text-right font-medium">Restaurer</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {entries.map((entry) => {
                    const action = ACTION_LABEL[entry.action_type];
                    return (
                      <tr key={entry.version_id} className="align-top hover:bg-surface-50">
                        <td className="px-4 py-3 text-xs whitespace-nowrap text-ink-500">
                          <div className="text-ink-900">{formatDate(entry.applied_at)}</div>
                          <div>{entry.applied_by}</div>
                        </td>
                        <td className="px-4 py-3 text-xs">
                          <div className="font-medium text-ink-900">
                            {entry.question_shortcut}
                            {entry.loop_iteration !== null && entry.loop_iteration > 1
                              ? ` · itération ${entry.loop_iteration}`
                              : ""}
                          </div>
                          <div className="text-ink-500">
                            Étude #{entry.survey_id} · Interview #{entry.interview_id}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <Badge tone={action.tone}>
                            v{entry.version_number} · {action.label}
                          </Badge>
                        </td>
                        <td className="max-w-xl px-4 py-3 text-sm text-ink-700">
                          <DiffViewer before={entry.previous_text} after={entry.applied_text} />
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex justify-end gap-1.5">
                            <Button
                              size="sm"
                              disabled={busy}
                              onClick={() =>
                                void runRollback("Revenir à la version précédente de cette réponse ?", () =>
                                  qcApi.rollbackCell(username, entry.item_id)
                                )
                              }
                            >
                              Version précédente
                            </Button>
                            <Button
                              size="sm"
                              variant="danger"
                              disabled={busy}
                              onClick={() =>
                                void runRollback("Restaurer le texte d'origine de cette réponse ?", () =>
                                  qcApi.rollbackCell(username, entry.item_id, 0)
                                )
                              }
                            >
                              Origine
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
