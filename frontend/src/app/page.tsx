"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { AllBatchesView } from "@/components/AllBatchesView";
import { BatchLauncher } from "@/components/BatchLauncher";
import { HistoryRollbackView } from "@/components/HistoryRollbackView";
import { AiInstructionsModal } from "@/components/AiInstructionsModal";
import { LoginScreen } from "@/components/LoginScreen";
import { ReviewWorkspace } from "@/components/ReviewWorkspace";
import { type AppView, Sidebar } from "@/components/Sidebar";
import { PasswordModal, UsersView } from "@/components/UsersView";
import { Banner } from "@/components/ui";
import { UNAUTHORIZED_EVENT, qcApi } from "@/lib/api";
import type { Account, Batch, HealthInfo } from "@/lib/types";

export default function HomePage() {
  // undefined = checking the session, null = logged out
  const [account, setAccount] = useState<Account | null | undefined>(undefined);

  useEffect(() => {
    qcApi
      .me()
      .then(setAccount)
      .catch(() => setAccount(null));
    const onUnauthorized = () => setAccount(null);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  if (account === undefined) {
    return <div className="flex min-h-screen items-center justify-center text-sm text-ink-500">Chargement…</div>;
  }
  if (account === null) return <LoginScreen onLoggedIn={setAccount} />;
  // key: a different account starts from a clean workspace
  return (
    <Workspace
      key={account.username}
      account={account}
      onLogout={() => {
        void qcApi.logout().finally(() => setAccount(null));
      }}
    />
  );
}

function Workspace({ account, onLogout }: { account: Account; onLogout: () => void }) {
  const username = account.username;
  const isAdmin = account.role === "admin";
  const [view, setView] = useState<AppView>("review");
  const [showInstructions, setShowInstructions] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [healthError, setHealthError] = useState(false);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [activeBatchId, setActiveBatchId] = useState<number | null>(null);
  const [historySurveyId, setHistorySurveyId] = useState<number | null>(null);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const hasAutoSelectedBatchRef = useRef(false);

  const refreshBatches = useCallback(async () => {
    try {
      const list = await qcApi.listBatches(username);
      setBatches((prev) => (JSON.stringify(prev) === JSON.stringify(list) ? prev : list));
      if (!hasAutoSelectedBatchRef.current) {
        hasAutoSelectedBatchRef.current = true;
        // Open the reviewer's own batch first, never one that is merely free
        const mine = list.find((b) => b.assigned_to === username);
        if (mine) setActiveBatchId((prev) => prev ?? mine.batch_id);
      }
    } catch {
      // The sidebar shows the API status; nothing else to do here.
    }
  }, [username]);

  const refreshOneBatch = useCallback(
    async (batchId: number) => {
      try {
        const updated = await qcApi.getBatch(username, batchId);
        setBatches((prev) =>
          prev.some((b) => b.batch_id === batchId)
            ? prev.map((b) => (b.batch_id === batchId ? updated : b))
            : [updated, ...prev]
        );
      } catch {
        // Taken by someone else in the meantime: it is no longer ours to show
        setBatches((prev) => prev.filter((b) => b.batch_id !== batchId));
      }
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
    // Fast while an analysis runs; otherwise slow, so batches taken by others disappear
    const timer = window.setInterval(() => void refreshBatches(), hasInFlightBatch ? 2500 : 30000);
    return () => window.clearInterval(timer);
  }, [hasInFlightBatch, refreshBatches]);

  const handleBatchUpdated = (updated: Batch) =>
    setBatches((prev) => prev.map((b) => (b.batch_id === updated.batch_id ? updated : b)));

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
        account={account}
        onShowInstructions={() => setShowInstructions(true)}
        onChangePassword={() => setShowPassword(true)}
        onLogout={onLogout}
        onShowShortcuts={() => setShowShortcuts(true)}
      />

      <main className="min-w-0 flex-1 px-4 py-6 lg:px-8">
        {notice && (
          <div className="mb-4">
            <Banner tone="success" onClose={() => setNotice(null)}>
              {notice}
            </Banner>
          </div>
        )}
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
            onBatchUpdated={handleBatchUpdated}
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
            account={account}
            onBatchUpdated={handleBatchUpdated}
          />
        )}

        {view === "history" && (
          <HistoryRollbackView username={username} initialSurveyId={historySurveyId} />
        )}

        {view === "users" && isAdmin && <UsersView currentUsername={username} />}
      </main>

      {showInstructions && (
        <AiInstructionsModal canEdit={isAdmin} onClose={() => setShowInstructions(false)} />
      )}

      {showPassword && (
        <PasswordModal
          askCurrent
          title="Changer de mot de passe"
          onClose={() => setShowPassword(false)}
          onSubmit={async (newPassword, currentPassword) => {
            try {
              await qcApi.changePassword(currentPassword, newPassword);
              setShowPassword(false);
              setNotice("Mot de passe modifié.");
            } catch (err) {
              window.alert(err instanceof Error ? err.message : "Modification impossible");
            }
          }}
        />
      )}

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
