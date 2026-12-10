"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { AllBatchesView } from "@/components/AllBatchesView";
import { BatchLauncher } from "@/components/BatchLauncher";
import { HistoryRollbackView } from "@/components/HistoryRollbackView";
import { ReviewWorkspace } from "@/components/ReviewWorkspace";
import { type AppView, Sidebar } from "@/components/Sidebar";
import { qcApi } from "@/lib/api";
import type { Batch, HealthInfo } from "@/lib/types";

const DEFAULT_USER = "operateur";

export default function HomePage() {
  const [view, setView] = useState<AppView>("review");
  const [username, setUsername] = useState(DEFAULT_USER);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [healthError, setHealthError] = useState(false);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [activeBatchId, setActiveBatchId] = useState<number | null>(null);
  const [historySurveyId, setHistorySurveyId] = useState<number | null>(null);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const hasAutoSelectedBatchRef = useRef(false);

  useEffect(() => {
    const saved = window.localStorage.getItem("askia_qc_user");
    if (saved) setUsername(saved);
  }, []);

  const handleUsernameChange = (next: string) => {
    setUsername(next);
    window.localStorage.setItem("askia_qc_user", next);
  };

  const refreshBatches = useCallback(async () => {
    try {
      const list = await qcApi.listBatches(username);
      setBatches((prev) => (JSON.stringify(prev) === JSON.stringify(list) ? prev : list));
      if (list.length > 0 && !hasAutoSelectedBatchRef.current) {
        hasAutoSelectedBatchRef.current = true;
        setActiveBatchId((prev) => prev ?? list[0].batch_id);
      }
    } catch {
      // The sidebar shows the API status; nothing else to do here.
    }
  }, [username]);

  const refreshOneBatch = useCallback(
    async (batchId: number) => {
      const updated = await qcApi.getBatch(username, batchId);
      setBatches((prev) =>
        prev.some((b) => b.batch_id === batchId)
          ? prev.map((b) => (b.batch_id === batchId ? updated : b))
          : [updated, ...prev]
      );
    },
    [username]
  );

  useEffect(() => {
    qcApi
      .getHealth(username)
      .then((h) => {
        setHealth(h);
        setHealthError(false);
      })
      .catch(() => {
        setHealth(null);
        setHealthError(true);
      });
    void refreshBatches();
  }, [refreshBatches, username]);

  // Poll only while a batch is being extracted or analysed
  const hasInFlightBatch = batches.some(
    (b) => b.status === "EXTRACTING" || b.status === "ANALYZING_AI"
  );
  useEffect(() => {
    if (!hasInFlightBatch) return;
    const timer = window.setInterval(() => void refreshBatches(), 2500);
    return () => window.clearInterval(timer);
  }, [hasInFlightBatch, refreshBatches]);

  const activeBatch =
    activeBatchId !== null ? batches.find((b) => b.batch_id === activeBatchId) ?? null : null;

  // Test studies allow-listed on the server are written to Askia as soon as an answer is validated
  const activeBatchWritable =
    activeBatch !== null &&
    health?.askia_read_only !== false &&
    (health?.askia_writable_survey_ids ?? []).includes(activeBatch.survey_id);

  const openReview = (batchId: number) => {
    setActiveBatchId(batchId);
    setView("review");
  };

  return (
    <div className="flex min-h-screen">
      <Sidebar
        view={view}
        onChangeView={setView}
        batchCount={batches.length}
        health={health}
        healthError={healthError}
        username={username}
        onChangeUsername={handleUsernameChange}
        onShowShortcuts={() => setShowShortcuts(true)}
      />

      <main className="min-w-0 flex-1 px-4 py-6 lg:px-8">
        {/* Review stays mounted to keep filters, selection and scroll when switching views */}
        <div className={view === "review" ? "" : "hidden"}>
          <ReviewWorkspace
            username={username}
            batch={activeBatch}
            batches={batches}
            onSelectBatch={setActiveBatchId}
            askiaReadOnly={health ? health.askia_read_only !== false && !activeBatchWritable : true}
            autoPush={activeBatchWritable}
            isActive={view === "review"}
            onRefreshBatch={refreshOneBatch}
            onGoToHistory={(surveyId) => {
              setHistorySurveyId(surveyId);
              setView("history");
            }}
            onGoToExtract={() => setView("extract")}
          />
        </div>

        {view === "extract" && (
          <BatchLauncher
            username={username}
            onBatchCreated={(created) => {
              setBatches((prev) => [created, ...prev]);
              openReview(created.batch_id);
            }}
          />
        )}

        {view === "batches" && (
          <AllBatchesView
            batches={batches}
            activeBatchId={activeBatchId}
            onOpenReview={openReview}
            onRefreshBatches={refreshBatches}
            onNewExtraction={() => setView("extract")}
          />
        )}

        {view === "history" && (
          <HistoryRollbackView username={username} initialSurveyId={historySurveyId} />
        )}
      </main>

      {showShortcuts && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          onClick={() => setShowShortcuts(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="shortcuts-title"
            className="w-full max-w-sm rounded-lg bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-line px-5 py-3">
              <h3 id="shortcuts-title" className="text-sm font-semibold">
                Raccourcis clavier
              </h3>
              <button
                type="button"
                onClick={() => setShowShortcuts(false)}
                aria-label="Fermer"
                className="rounded p-1 text-ink-500 hover:bg-surface-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <dl className="space-y-2.5 px-5 py-4 text-sm">
              <Shortcut keys={["↑", "↓"]}>Réponse précédente / suivante</Shortcut>
              <Shortcut keys={["V"]}>Valider la réponse active</Shortcut>
              <Shortcut keys={["R"]}>Rejeter (garder le texte original)</Shortcut>
              <Shortcut keys={["E"]}>Modifier le texte de la réponse active</Shortcut>
            </dl>
          </div>
        </div>
      )}
    </div>
  );
}

function Shortcut({ keys, children }: { keys: string[]; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <dd className="text-ink-700">{children}</dd>
      <dt className="flex gap-1">
        {keys.map((k) => (
          <kbd
            key={k}
            className="min-w-6 rounded border border-line bg-surface-100 px-1.5 py-0.5 text-center text-xs text-ink-700"
          >
            {k}
          </kbd>
        ))}
      </dt>
    </div>
  );
}
