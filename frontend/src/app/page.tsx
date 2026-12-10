"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Database,
  FolderKanban,
  HelpCircle,
  History,
  LayoutList,
  X,
} from "lucide-react";
import { AllBatchesView } from "@/components/AllBatchesView";
import { BatchLauncher } from "@/components/BatchLauncher";
import { HistoryRollbackView } from "@/components/HistoryRollbackView";
import { ReviewWorkspace } from "@/components/ReviewWorkspace";
import { TopNav } from "@/components/TopNav";
import { qcApi } from "@/lib/api";
import type { Batch, HealthInfo } from "@/lib/types";

type RailTab = "review" | "batches" | "all_batches" | "history";

export default function HomePage() {
  const [activeTab, setActiveTab] = useState<RailTab>("review");
  const [username, setUsername] = useState("claire.m");
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [batches, setBatches] = useState<Batch[]>([]);
  const [activeBatchId, setActiveBatchId] = useState<number | null>(null);
  const [historySurveyId, setHistorySurveyId] = useState<number | null>(null);
  const [showHelp, setShowHelp] = useState(false);
  const hasAutoSelectedBatchRef = useRef(false);

  const [counters, setCounters] = useState({
    validated: 0,
    total: 5,
    alerts: 1,
  });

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
      setBatches((prev) => {
        if (prev.length === list.length && JSON.stringify(prev) === JSON.stringify(list)) {
          return prev;
        }
        return list;
      });
      if (list.length > 0 && !hasAutoSelectedBatchRef.current) {
        hasAutoSelectedBatchRef.current = true;
        setActiveBatchId((prev) => prev ?? list[0].batch_id);
      }
    } catch {
      // keep demo mode smoothly when backend isn't running
    }
  }, [username]);

  const refreshOneBatch = useCallback(
    async (batchId: number) => {
      const updated = await qcApi.getBatch(username, batchId);
      setBatches((prev) => {
        const exists = prev.some((b) => b.batch_id === batchId);
        return exists
          ? prev.map((b) => (b.batch_id === batchId ? updated : b))
          : [updated, ...prev];
      });
    },
    [username]
  );

  useEffect(() => {
    qcApi.getHealth(username).then(setHealth).catch(() => setHealth(null));
    void refreshBatches();
  }, [refreshBatches, username]);

  const hasInFlightBatch = batches.some((b) => {
    if (b.status !== "EXTRACTING" && b.status !== "ANALYZING_AI") return false;
    if (b.batch_id === activeBatchId) return true;
    const ageMs = Date.now() - new Date(b.created_at + "Z").getTime();
    return Number.isFinite(ageMs) && ageMs < 30 * 60 * 1000;
  });

  useEffect(() => {
    if (!hasInFlightBatch) return;
    const timer = window.setInterval(() => {
      void refreshBatches();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [hasInFlightBatch, refreshBatches]);

  const activeBatch =
    activeBatchId !== null
      ? batches.find((b) => b.batch_id === activeBatchId) ?? null
      : null;

  const progressPercent =
    counters.total > 0 ? Math.round((counters.validated / counters.total) * 100) : 0;

  const handleSyncCounters = useCallback(
    (validated: number, total: number, alerts: number) => {
      setCounters((prev) =>
        prev.validated === validated && prev.total === total && prev.alerts === alerts
          ? prev
          : { validated, total, alerts }
      );
    },
    []
  );

  return (
    <div className="flex min-h-screen flex-col bg-[#0F1117] text-gray-100">
      <TopNav
        batches={batches}
        activeBatchId={activeBatchId}
        onSelectBatch={(id) => {
          setActiveBatchId(id);
          setActiveTab("review");
        }}
        username={username}
        onChangeUsername={handleUsernameChange}
        health={health}
        progressPercent={progressPercent}
        validatedCount={counters.validated}
        totalCount={counters.total}
        alertCount={counters.alerts}
      />

      <div className="flex flex-1">
        {/* Narrow Left Icon Rail */}
        <aside className="flex w-13 shrink-0 flex-col items-center justify-between border-r border-[#2A2F3D] bg-[#181B23] py-3">
          <div className="flex flex-col items-center gap-2">
            <RailButton
              active={activeTab === "review"}
              onClick={() => setActiveTab("review")}
              title="Tableau de revue (Contrôle de masse)"
              icon={<LayoutList className="h-4 w-4" />}
            />
            <RailButton
              active={activeTab === "batches"}
              onClick={() => setActiveTab("batches")}
              title="Nouvelle extraction AskiaField"
              icon={<Database className="h-4 w-4" />}
            />
            <RailButton
              active={activeTab === "all_batches"}
              onClick={() => setActiveTab("all_batches")}
              title={`Tous les lots (${batches.length})`}
              icon={<FolderKanban className="h-4 w-4" />}
            />
            <RailButton
              active={activeTab === "history"}
              onClick={() => setActiveTab("history")}
              title="Historique & Rollback"
              icon={<History className="h-4 w-4" />}
            />
          </div>

          <RailButton
            active={showHelp}
            onClick={() => setShowHelp((v) => !v)}
            title="Aide & Raccourcis clavier"
            icon={<HelpCircle className="h-4 w-4" />}
          />
        </aside>

        {/* Main Content (keep ReviewWorkspace & BatchLauncher mounted to preserve state & current batch stats) */}
        <main className="min-w-0 flex-1">
          <div className={activeTab === "review" ? "" : "hidden"}>
            <ReviewWorkspace
              username={username}
              batch={activeBatch}
              askiaReadOnly={health?.askia_read_only ?? true}
              isActive={activeTab === "review"}
              onRefreshBatch={refreshOneBatch}
              onGoToHistory={(surveyId) => {
                setHistorySurveyId(surveyId);
                setActiveTab("history");
              }}
              onSyncCounters={handleSyncCounters}
            />
          </div>

          <div className={activeTab === "batches" ? "p-4 sm:p-6" : "hidden"}>
            <BatchLauncher
              username={username}
              currentBatch={activeBatch ?? batches[0] ?? null}
              totalBatchCount={batches.length}
              onBatchCreated={(created) => {
                setBatches((prev) => [created, ...prev]);
                setActiveBatchId(created.batch_id);
                setActiveTab("review");
              }}
              onOpenReview={(batchId) => {
                setActiveBatchId(batchId);
                setActiveTab("review");
              }}
              onOpenAllBatches={() => setActiveTab("all_batches")}
              onRefreshBatches={refreshBatches}
            />
          </div>

          {activeTab === "all_batches" && (
            <div className="p-4 sm:p-6">
              <AllBatchesView
                batches={batches}
                activeBatchId={activeBatchId}
                onOpenReview={(batchId) => {
                  setActiveBatchId(batchId);
                  setActiveTab("review");
                }}
                onRefreshBatches={refreshBatches}
              />
            </div>
          )}

          {activeTab === "history" && (
            <div className="p-4 sm:p-6">
              <HistoryRollbackView
                username={username}
                initialSurveyId={historySurveyId}
              />
            </div>
          )}
        </main>
      </div>

      {/* Help / Shortcuts Modal */}
      {showHelp && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
          onClick={() => setShowHelp(false)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-[#2A2F3D] bg-[#181B23] p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 flex items-center justify-between border-b border-[#2A2F3D] pb-2">
              <h3 className="text-sm font-bold text-white">Aide &amp; Raccourcis Clavier</h3>
              <button
                type="button"
                onClick={() => setShowHelp(false)}
                className="rounded p-1 text-gray-400 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <ul className="space-y-2 text-xs text-gray-300">
              <li>
                <kbd className="rounded bg-[#0F1117] px-2 py-0.5 font-mono text-white">↑ / ↓</kbd>{" "}
                Naviguer entre les verbatims
              </li>
              <li>
                <kbd className="rounded bg-[#0F1117] px-2 py-0.5 font-mono text-white">V</kbd>{" "}
                Approuver la ligne active
              </li>
              <li>
                <kbd className="rounded bg-[#0F1117] px-2 py-0.5 font-mono text-white">I</kbd>{" "}
                Rejeter / Ignorer la ligne active
              </li>
              <li>
                <strong>Double-clic</strong> ou icône crayon sur une cellule verte : édition manuelle directe.
              </li>
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}

function RailButton({
  active,
  onClick,
  title,
  icon,
}: {
  active: boolean;
  onClick: () => void;
  title: string;
  icon: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className={`flex h-9 w-9 items-center justify-center rounded-lg border transition ${
        active
          ? "border-[#6366F1] bg-[#6366F1]/20 text-white"
          : "border-transparent text-gray-400 hover:border-[#2A2F3D] hover:bg-[#0F1117] hover:text-gray-100"
      }`}
    >
      {icon}
    </button>
  );
}
