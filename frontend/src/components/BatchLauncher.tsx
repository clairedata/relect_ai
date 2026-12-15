"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Search, Sparkles } from "lucide-react";
import { qcApi } from "@/lib/api";
import type { Batch, OpenQuestion, Survey } from "@/lib/types";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Field,
  PageHeader,
  inputClass,
  textareaClass,
} from "@/components/ui";

interface BatchLauncherProps {
  username: string;
  onBatchCreated: (batch: Batch) => void;
}

type QuestionScope = "entered" | "with_list" | "all";

const SCOPES: { value: QuestionScope; label: string }[] = [
  { value: "entered", label: "Saisies + Autres précisez" },
  { value: "with_list", label: "+ Champs fiche" },
  { value: "all", label: "Toutes" },
];

const keyOf = (q: OpenQuestion) => `${q.table_name}::${q.column_name}`;
const isDefaultSelected = (q: OpenQuestion) =>
  (!q.is_hidden && !q.is_list_field) || Boolean(q.is_autre_precisez) || Boolean(q.is_precoded);

export function BatchLauncher({ username, onBatchCreated }: BatchLauncherProps) {
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [surveyQuery, setSurveyQuery] = useState("");
  const [selectedSurveyId, setSelectedSurveyId] = useState<number | null>(null);
  const [questions, setQuestions] = useState<OpenQuestion[]>([]);
  const [scope, setScope] = useState<QuestionScope>("entered");
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [loadingSurveys, setLoadingSurveys] = useState(true);
  const [loadingQuestions, setLoadingQuestions] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const promptRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoadingSurveys(true);
    qcApi
      .listSurveys(username)
      .then((list) => {
        if (!cancelled) setSurveys(list);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Erreur de chargement des études");
      })
      .finally(() => {
        if (!cancelled) setLoadingSurveys(false);
      });
    return () => {
      cancelled = true;
    };
  }, [username]);

  useEffect(() => {
    if (selectedSurveyId === null) {
      setQuestions([]);
      return;
    }
    let cancelled = false;
    setLoadingQuestions(true);
    setError(null);
    qcApi
      .listOpenQuestions(username, selectedSurveyId, true)
      .then((qs) => {
        if (cancelled) return;
        const usable = qs.filter((q) => !q.is_seed);
        setQuestions(usable);
        setSelectedKeys(new Set(usable.filter(isDefaultSelected).map(keyOf)));
        if (promptRef.current) {
          promptRef.current.value =
            window.localStorage.getItem(`askia_qc_prompt_${selectedSurveyId}`) ?? "";
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Erreur de lecture du schéma");
      })
      .finally(() => {
        if (!cancelled) setLoadingQuestions(false);
      });
    return () => {
      cancelled = true;
    };
  }, [username, selectedSurveyId]);

  const filteredSurveys = useMemo(() => {
    const q = surveyQuery.trim().toLowerCase();
    if (!q) return surveys;
    return surveys.filter(
      (s) => s.name.toLowerCase().includes(q) || String(s.survey_id).includes(q)
    );
  }, [surveyQuery, surveys]);

  const visibleQuestions = questions.filter((q) => {
    if (scope === "entered") return isDefaultSelected(q);
    if (scope === "with_list") return !q.is_hidden || q.is_autre_precisez || q.is_precoded;
    return true;
  });

  const selectedSurvey = surveys.find((s) => s.survey_id === selectedSurveyId) ?? null;
  const selectedCount = questions.filter((q) => selectedKeys.has(keyOf(q))).length;
  const responseCount = questions
    .filter((q) => selectedKeys.has(keyOf(q)))
    .reduce((acc, q) => acc + (q.response_count ?? 0), 0);

  const toggleKey = (key: string) =>
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const allVisibleSelected =
    visibleQuestions.length > 0 && visibleQuestions.every((q) => selectedKeys.has(keyOf(q)));

  const toggleAllVisible = () =>
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      for (const q of visibleQuestions) {
        if (allVisibleSelected) next.delete(keyOf(q));
        else next.add(keyOf(q));
      }
      return next;
    });

  const handleLaunch = async () => {
    if (selectedSurveyId === null) return;
    const chosen = questions.filter((q) => selectedKeys.has(keyOf(q)));
    if (chosen.length === 0) {
      setError("Sélectionnez au moins une question ouverte à contrôler.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const prompt = (promptRef.current?.value ?? "").trim();
      const storageKey = `askia_qc_prompt_${selectedSurveyId}`;
      if (prompt) window.localStorage.setItem(storageKey, prompt);
      else window.localStorage.removeItem(storageKey);
      const created = await qcApi.createBatch(username, {
        survey_id: selectedSurveyId,
        questions: chosen,
        run_ai_sync: false,
        custom_prompt: prompt || null,
      });
      onBatchCreated(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Échec de l'extraction");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Nouvelle extraction"
        description="Seules les interviews terminées (Completed = 1) et les questions ouvertes sont lues dans Askia."
      />

      {error && (
        <div className="mb-4">
          <Banner tone="error" onClose={() => setError(null)}>
            {error}
          </Banner>
        </div>
      )}

      <div className="grid gap-5 xl:grid-cols-[320px_minmax(0,1fr)_320px]">
        {/* 1. Study */}
        <Card className="flex max-h-[calc(100vh-170px)] flex-col">
          <CardHeader title="1. Étude" description={`${surveys.length} études disponibles`} />
          <div className="border-b border-line p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-ink-400" />
              <input
                value={surveyQuery}
                onChange={(e) => setSurveyQuery(e.target.value)}
                placeholder="Rechercher par nom ou n°…"
                className={`${inputClass} pl-9`}
              />
            </div>
          </div>
          <div className="min-h-40 flex-1 overflow-y-auto p-2">
            {loadingSurveys ? (
              <p className="p-4 text-center text-sm text-ink-500">Chargement des études…</p>
            ) : filteredSurveys.length === 0 ? (
              <p className="p-4 text-center text-sm text-ink-500">Aucune étude trouvée.</p>
            ) : (
              filteredSurveys.map((s) => {
                const active = s.survey_id === selectedSurveyId;
                return (
                  <button
                    key={s.survey_id}
                    type="button"
                    onClick={() => setSelectedSurveyId(s.survey_id)}
                    className={`flex w-full items-baseline gap-2 rounded-md px-3 py-2 text-left text-sm transition ${
                      active
                        ? "bg-brand-50 font-medium text-brand-900 ring-1 ring-brand-200"
                        : "text-ink-700 hover:bg-surface-100"
                    }`}
                  >
                    <span className="w-10 shrink-0 text-xs tabular-nums text-ink-500">
                      #{s.survey_id}
                    </span>
                    <span className="min-w-0 break-words">{s.name}</span>
                  </button>
                );
              })
            )}
          </div>
        </Card>

        {/* 2. Questions */}
        <Card className="flex max-h-[calc(100vh-170px)] flex-col">
          <CardHeader
            title="2. Questions ouvertes"
            description={
              selectedSurvey
                ? `${visibleQuestions.length} affichée(s) sur ${questions.length}`
                : "Choisissez d'abord une étude"
            }
            actions={
              selectedSurvey && visibleQuestions.length > 0 ? (
                <Button size="sm" variant="ghost" onClick={toggleAllVisible}>
                  {allVisibleSelected ? "Tout décocher" : "Tout cocher"}
                </Button>
              ) : undefined
            }
          />
          {selectedSurvey && (
            <div className="flex gap-1 border-b border-line px-4 py-2.5">
              {SCOPES.map((s) => (
                <button
                  key={s.value}
                  type="button"
                  onClick={() => setScope(s.value)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    scope === s.value
                      ? "bg-ink-900 text-white"
                      : "text-ink-600 hover:bg-surface-100"
                  }`}
                >
                  {s.label}
                </button>
              ))}
            </div>
          )}
          <div className="min-h-40 flex-1 overflow-y-auto">
            {!selectedSurvey ? (
              <EmptyState
                title="Aucune étude sélectionnée"
                description="Sélectionnez une étude dans la liste de gauche pour afficher ses questions ouvertes."
              />
            ) : loadingQuestions ? (
              <p className="p-6 text-center text-sm text-ink-500">Lecture du schéma Askia…</p>
            ) : visibleQuestions.length === 0 ? (
              <EmptyState
                title="Aucune question ouverte"
                description="Cette étude n'a pas de réponse ouverte saisie sur des interviews terminées."
              />
            ) : (
              <ul className="divide-y divide-line">
                {visibleQuestions.map((q) => {
                  const key = keyOf(q);
                  const checked = selectedKeys.has(key);
                  return (
                    <li key={key}>
                      <button
                        type="button"
                        onClick={() => toggleKey(key)}
                        aria-pressed={checked}
                        className={`flex w-full items-start gap-3 px-4 py-3 text-left transition ${
                          checked ? "bg-brand-50/50" : "hover:bg-surface-50"
                        }`}
                      >
                        <span
                          className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                            checked ? "border-brand-600 bg-brand-600 text-white" : "border-slate-300 bg-white"
                          }`}
                        >
                          {checked && <Check className="h-3 w-3" strokeWidth={3} />}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span className="text-sm font-medium text-ink-900">
                              {q.shortcut || q.column_name}
                            </span>
                            {q.is_autre_precisez && (
                              <Badge tone="violet">
                                {q.coding_kind === "autre" && q.precoded_with
                                  ? `Autres précisez · recodable dans ${q.precoded_with}`
                                  : "Autres précisez"}
                              </Badge>
                            )}
                            {q.is_list_field && (
                              <Badge tone="neutral">Fiche · non analysée par l&apos;IA</Badge>
                            )}
                            {q.is_precoded && (
                              <Badge tone="violet">Précodée · codée dans {q.precoded_with}</Badge>
                            )}
                            {q.is_hidden && !q.is_autre_precisez && !q.is_precoded && (
                              <Badge tone="warning">Masquée</Badge>
                            )}
                          </span>
                          <span className="mt-0.5 line-clamp-2 block text-xs text-ink-500">
                            {q.question_label}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Card>

        {/* 3. Launch */}
        <Card className="h-fit">
          <CardHeader title="3. Lancement" />
          <div className="space-y-4 p-5">
            <dl className="space-y-2 text-sm">
              <div className="flex justify-between gap-3">
                <dt className="text-ink-500">Étude</dt>
                <dd className="text-right font-medium text-ink-900">
                  {selectedSurvey ? `#${selectedSurvey.survey_id}` : "—"}
                </dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-ink-500">Questions</dt>
                <dd className="font-medium tabular-nums text-ink-900">{selectedCount}</dd>
              </div>
              {responseCount > 0 && (
                <div className="flex justify-between gap-3">
                  <dt className="text-ink-500">Réponses estimées</dt>
                  <dd className="font-medium tabular-nums text-ink-900">
                    {responseCount.toLocaleString("fr-FR")}
                  </dd>
                </div>
              )}
            </dl>

            <Field
              label="Consignes pour l'IA (facultatif)"
              hint="Mémorisées pour cette étude et réutilisées lors des relances."
            >
              <textarea
                ref={promptRef}
                rows={4}
                disabled={selectedSurveyId === null}
                placeholder="Ex. : les numéros de téléphone sont valides ; conserver les sigles ; ignorer le suffixe // CT"
                className={textareaClass}
              />
            </Field>

            <Button
              variant="primary"
              className="w-full"
              loading={submitting}
              disabled={selectedSurveyId === null || selectedCount === 0}
              icon={<Sparkles className="h-4 w-4" />}
              onClick={() => void handleLaunch()}
            >
              {submitting ? "Extraction en cours…" : "Extraire et analyser"}
            </Button>
            <p className="text-xs text-ink-500">
              L&apos;analyse IA se poursuit en arrière-plan ; vous pouvez commencer la relecture dès
              l&apos;ouverture du lot.
            </p>
          </div>
        </Card>
      </div>
    </div>
  );
}
