"use client";

import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Loader2,
  Pencil,
  RefreshCw,
  Send,
} from "lucide-react";
import { GlobalAIPromptBar, type PromptTargetScope } from "@/components/GlobalAIPromptBar";
import { qcApi } from "@/lib/api";
import { DEMO_INTERVIEW_PROFILES, DEMO_MATRIX } from "@/lib/demoData";
import type { Batch, BatchMatrix, PushResult, QCItem } from "@/lib/types";

interface ReviewWorkspaceProps {
  username: string;
  batch: Batch | null;
  askiaReadOnly?: boolean;
  isActive?: boolean;
  onRefreshBatch: (batchId: number) => Promise<void>;
  onGoToHistory: (surveyId: number) => void;
  onSyncCounters?: (validated: number, total: number, alerts: number) => void;
}

type StatusFilter = "ALL" | "UNREVIEWED" | "APPROVED" | "CONFLICT" | "REJECTED";
type AIFilter = "INCORRECT_ONLY" | "ALL";

function isFlaggedByAI(it: QCItem): boolean {
  const effectiveText = (it.human_final_text ?? it.ai_proposed_text ?? it.raw_text).trim();
  const rawTrimmed = it.raw_text.trim();
  const reasonLow = (it.ai_reason ?? "").toLowerCase();

  if (
    it.ai_status === "SEMANTIC_ANOMALY" ||
    it.ai_status === "AI_ERROR" ||
    it.review_status === "CONFLICT"
  ) {
    return true;
  }
  if (effectiveText !== rawTrimmed) {
    return true;
  }
  if (
    it.ai_status === "ORTHO_FIX" &&
    !reasonLow.includes("aucune correction") &&
    !reasonLow.includes("aucune faute") &&
    effectiveText !== rawTrimmed
  ) {
    return true;
  }
  return false;
}

export function ReviewWorkspace({
  username,
  batch,
  askiaReadOnly = true,
  isActive = true,
  onRefreshBatch,
  onGoToHistory,
  onSyncCounters,
}: ReviewWorkspaceProps) {
  const isDemoMode = batch === null;
  const [matrix, setMatrix] = useState<BatchMatrix>(DEMO_MATRIX);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [activeItemId, setActiveItemId] = useState<number | null>(null);

  // Zone B: Global AI Prompt Bar target state (input text lives in GlobalAIPromptBar for 0ms typing)
  const [promptScope, setPromptScope] = useState<PromptTargetScope>("ALL");
  const [promptColumnKey, setPromptColumnKey] = useState<string>("");
  const promptInputRef = useRef<HTMLInputElement | null>(null);

  const batchId = batch?.batch_id ?? null;
  const surveyId = batch?.survey_id ?? null;
  const batchStatus = batch?.status ?? null;
  const prevBatchStatusRef = useRef<string | null>(null);

  // Zone D Right Sidebar Filters & Pagination
  const INTERVIEWS_PER_PAGE = 40;
  const [questionFilter, setQuestionFilter] = useState<string>("ALL");
  const [aiFilter, setAiFilter] = useState<AIFilter>("INCORRECT_ONLY");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("ALL");
  const [currentPage, setCurrentPage] = useState(0);

  // Inline cell editing state (draft text lives in InlineCellEditor for 0ms typing)
  const [editingItemId, setEditingItemId] = useState<number | null>(null);

  useEffect(() => {
    setCurrentPage(0);
  }, [batchId, questionFilter, aiFilter, statusFilter]);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [aiCommandRunning, setAiCommandRunning] = useState(false);
  const [banner, setBanner] = useState<{
    type: "success" | "error" | "info";
    message: string;
    reminder?: string | null;
  } | null>(null);

  const loadMatrix = useCallback(
    async (silent = false) => {
      if (batchId === null) {
        setMatrix(DEMO_MATRIX);
        return;
      }
      if (!silent) setLoading(true);
      try {
        const data = await qcApi.getBatchMatrix(username, batchId);
        setMatrix(data);
      } catch (err) {
        setBanner({
          type: "error",
          message: err instanceof Error ? err.message : "Erreur de chargement",
        });
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [batchId, username]
  );

  useEffect(() => {
    void loadMatrix(false);
  }, [loadMatrix]);

  // Only refresh silently if the active batch just finished analyzing in the background
  useEffect(() => {
    const prev = prevBatchStatusRef.current;
    prevBatchStatusRef.current = batchStatus;
    if (
      (prev === "EXTRACTING" || prev === "ANALYZING_AI") &&
      batchStatus === "READY_FOR_REVIEW"
    ) {
      void loadMatrix(true);
      setBanner({
        type: "success",
        message: "Analyse IA terminée et résultats actualisés.",
      });
    }
  }, [batchStatus, loadMatrix]);

  const applyItemsUpdate = useCallback((updatedList: QCItem[]) => {
    const byId = new Map(updatedList.map((u) => [u.item_id, u]));
    setMatrix((prev) => ({
      ...prev,
      rows: prev.rows.map((row) => {
        const nextCells: Record<string, QCItem[]> = {};
        for (const [k, list] of Object.entries(row.cells)) {
          nextCells[k] = list.map((c) => byId.get(c.item_id) ?? c);
        }
        return { ...row, cells: nextCells };
      }),
    }));
  }, []);

  const controllableColumns = useMemo(
    () => matrix.columns.filter((c) => !c.is_seed && !c.shortcut.toLowerCase().includes("seed")),
    [matrix.columns]
  );

  const controllableColumnKeys = useMemo(
    () => new Set(controllableColumns.map((c) => c.column_key)),
    [controllableColumns]
  );

  // Flatten items grouped per interview for clean rowspan rendering & keyboard navigation
  const groupedRows = useMemo(() => {
    return matrix.rows
      .map((row) => {
        const orderedItems: { colKey: string; shortcut: string; item: QCItem }[] = [];
        for (const col of controllableColumns) {
          const list = row.cells[col.column_key] ?? [];
          for (const it of list) {
            if (aiFilter === "INCORRECT_ONLY" && !isFlaggedByAI(it)) {
              continue;
            }
            if (questionFilter !== "ALL") {
              const key = `${it.target_table}::${it.question_shortcut}`;
              if (key !== questionFilter) continue;
            }
            if (statusFilter !== "ALL" && it.review_status !== statusFilter) {
              continue;
            }
            orderedItems.push({
              colKey: col.column_key,
              shortcut: col.shortcut,
              item: it,
            });
          }
        }
        return {
          ...row,
          orderedItems,
        };
      })
      .filter((r) => r.orderedItems.length > 0);
  }, [aiFilter, controllableColumns, matrix.rows, questionFilter, statusFilter]);

  const totalPages = Math.max(1, Math.ceil(groupedRows.length / INTERVIEWS_PER_PAGE));
  const safePage = Math.min(currentPage, totalPages - 1);
  const pagedGroupedRows = useMemo(
    () =>
      groupedRows.slice(
        safePage * INTERVIEWS_PER_PAGE,
        (safePage + 1) * INTERVIEWS_PER_PAGE
      ),
    [groupedRows, safePage]
  );

  const visibleFlatItems = useMemo(
    () => pagedGroupedRows.flatMap((r) => r.orderedItems.map((o) => o.item)),
    [pagedGroupedRows]
  );

  const totalFilteredItemCount = useMemo(
    () => groupedRows.reduce((acc, r) => acc + r.orderedItems.length, 0),
    [groupedRows]
  );

  const allItems = useMemo(
    () =>
      matrix.rows.flatMap((r) =>
        Object.entries(r.cells)
          .filter(([colKey]) => controllableColumnKeys.has(colKey))
          .flatMap(([, list]) => list)
      ),
    [controllableColumnKeys, matrix.rows]
  );

  const actionableItems = useMemo(() => allItems.filter(isFlaggedByAI), [allItems]);

  const activeInterviewRow = useMemo(() => {
    if (activeItemId === null) return groupedRows[0] ?? null;
    const found = visibleFlatItems.find((it) => it.item_id === activeItemId);
    if (!found) return groupedRows[0] ?? null;
    return matrix.rows.find((r) => r.interview_id === found.interview_id) ?? null;
  }, [activeItemId, groupedRows, matrix.rows, visibleFlatItems]);

  const getInterviewLabel = useCallback(
    (row: { interview_id: number; seed_value?: string | null }) =>
      row.seed_value && row.seed_value.trim().length > 0
        ? `SEED ${row.seed_value.trim()}`
        : `Interview #${row.interview_id}`,
    []
  );

  // Sync top header progression metrics (tracks items requiring review when filtering errors only)
  useEffect(() => {
    if (!onSyncCounters) return;
    const baseList = aiFilter === "INCORRECT_ONLY" ? actionableItems : allItems;
    const total = baseList.length;
    const validated = baseList.filter(
      (i) => i.review_status === "APPROVED" || i.review_status === "PUSHED"
    ).length;
    const alerts = matrix.rows.filter((r) => r.global_status !== "OK").length;
    onSyncCounters(validated, total, alerts);
  }, [actionableItems, aiFilter, allItems, matrix.rows, onSyncCounters]);

  // Keep activeItemId valid
  useEffect(() => {
    if (visibleFlatItems.length === 0) {
      setActiveItemId(null);
      return;
    }
    if (!visibleFlatItems.some((it) => it.item_id === activeItemId)) {
      setActiveItemId(visibleFlatItems[0].item_id);
    }
  }, [activeItemId, visibleFlatItems]);

  const handleDecideSingle = useCallback(
    async (item: QCItem, decision: "APPROVED" | "REJECTED", finalText?: string) => {
      const chosenText =
        decision === "APPROVED"
          ? finalText ?? item.human_final_text ?? item.ai_proposed_text ?? item.raw_text
          : item.raw_text;

      // Apply optimistically right away so clicking Approuver / Rejeter feels instantaneous
      applyItemsUpdate([
        {
          ...item,
          human_final_text: chosenText,
          review_status: decision,
          reviewed_by: username,
        },
      ]);
      setEditingItemId(null);

      if (isDemoMode) {
        return;
      }

      try {
        const updated = await qcApi.decideItem(username, item.item_id, decision, chosenText);
        applyItemsUpdate([updated]);
        if (batch) void onRefreshBatch(batch.batch_id);
      } catch (err) {
        applyItemsUpdate([item]);
        setBanner({
          type: "error",
          message: err instanceof Error ? err.message : "Erreur de mise à jour",
        });
      }
    },
    [applyItemsUpdate, batch, isDemoMode, onRefreshBatch, username]
  );

  const handleBulkDecide = useCallback(
    async (
      itemIds: number[],
      mode: "use_ai_proposal" | "reject",
      successMsg: string
    ) => {
      if (itemIds.length === 0) return;

      if (isDemoMode) {
        const idSet = new Set(itemIds);
        const updated = allItems
          .filter((it) => idSet.has(it.item_id))
          .map((it) => ({
            ...it,
            human_final_text:
              mode === "reject"
                ? it.raw_text
                : it.human_final_text ?? it.ai_proposed_text ?? it.raw_text,
            review_status: (mode === "reject" ? "REJECTED" : "APPROVED") as QCItem["review_status"],
            reviewed_by: username,
          }));
        applyItemsUpdate(updated);
        setSelectedIds(new Set());
        setBanner({ type: "info", message: successMsg });
        return;
      }

      if (!batch) return;
      setBusy(true);
      try {
        const res = await qcApi.bulkDecide(username, batch.batch_id, itemIds, mode);
        applyItemsUpdate(res.items);
        setSelectedIds(new Set());
        await onRefreshBatch(batch.batch_id);
        setBanner({ type: "info", message: successMsg });
      } catch (err) {
        setBanner({
          type: "error",
          message: err instanceof Error ? err.message : "Erreur d'action en masse",
        });
      } finally {
        setBusy(false);
      }
    },
    [allItems, applyItemsUpdate, batch, isDemoMode, onRefreshBatch, username]
  );

  const handleGlobalAICommand = useCallback(
    async (rawInstr: string): Promise<boolean> => {
      const instr = rawInstr.trim();
      if (instr.length < 3 || aiCommandRunning || busy) return false;

      if (isDemoMode) {
        const codeMatch = instr.match(/(code\s*\d+[^,.]*)/i);
        const codeTag = codeMatch ? `→ [${codeMatch[1].trim()}]` : "";
        const replaceMatch = instr.match(
          /remplace[r]?\s+["«']?([^"»']+?)["»']?\s+par\s+["«']?([^"»'\n]+?)["»']?$/i
        );
        const keywords = (instr.match(/[A-Za-zÀ-ÿ]{4,}/g) ?? [])
          .map((w) => w.toLowerCase())
          .filter(
            (w) =>
              !["tous", "toutes", "dans", "pour", "avec", "recoder", "synonymes", "modifier"].includes(
                w
              )
          );

        const scoped = allItems.filter((it) => {
          if (promptScope === "QUESTION" && promptColumnKey) {
            return `${it.target_table}::${it.question_shortcut}` === promptColumnKey;
          }
          if (promptScope === "INTERVIEW" && activeInterviewRow) {
            return it.interview_id === activeInterviewRow.interview_id;
          }
          return true;
        });

        const updated: QCItem[] = [];
        for (const it of scoped) {
          const currentTxt = it.ai_proposed_text ?? it.raw_text;
          const low = currentTxt.toLowerCase();
          let nextTxt: string | null = null;

          if (replaceMatch) {
            const [, src, dst] = replaceMatch;
            if (src && low.includes(src.trim().toLowerCase())) {
              const escaped = src.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
              nextTxt = currentTxt.replace(new RegExp(escaped, "gi"), dst.trim());
            }
          } else if (codeTag && (keywords.length === 0 || keywords.some((kw) => low.includes(kw)))) {
            nextTxt = currentTxt.includes(codeTag) ? currentTxt : `${currentTxt}\n${codeTag}`;
          } else if (instr.toLowerCase().includes("majuscule") && currentTxt.length > 0) {
            nextTxt = currentTxt[0].toUpperCase() + currentTxt.slice(1);
          } else if (!codeTag) {
            const tag = `→ [IA : ${instr.slice(0, 48)}]`;
            nextTxt = currentTxt.includes(tag) ? currentTxt : `${currentTxt}\n${tag}`;
          }

          if (nextTxt !== null && nextTxt !== currentTxt) {
            updated.push({
              ...it,
              ai_status: "ORTHO_FIX",
              ai_proposed_text: nextTxt,
              human_final_text: null,
              ai_reason: `Instruction globale : ${instr}`,
              review_status: "UNREVIEWED",
            });
          }
        }

        if (updated.length > 0) {
          applyItemsUpdate(updated);
        }
        setBanner({
          type: updated.length > 0 ? "success" : "info",
          message:
            updated.length > 0
              ? `Réponse IA appliquée et actualisée sur ${updated.length} verbatim(s) (mode démo).`
              : "Aucun verbatim modifié par cette instruction (mode démo).",
        });
        return true;
      }

      if (!batch) return false;
      setAiCommandRunning(true);
      setBusy(true);
      setBanner({ type: "info", message: "Exécution de l'instruction IA et actualisation..." });
      try {
        const res = await qcApi.runAICommand(username, batch.batch_id, {
          instruction: instr,
          target_scope: promptScope,
          target_column_key: promptScope === "QUESTION" ? promptColumnKey || null : null,
          target_interview_id:
            promptScope === "INTERVIEW" && activeInterviewRow
              ? activeInterviewRow.interview_id
              : null,
        });
        if (res.items.length > 0) {
          applyItemsUpdate(res.items);
        }
        await Promise.all([loadMatrix(true), onRefreshBatch(batch.batch_id)]);
        setBanner({
          type: res.updated_count > 0 ? "success" : "info",
          message: res.message,
        });
        return true;
      } catch (err) {
        setBanner({
          type: "error",
          message: err instanceof Error ? err.message : "Erreur lors de la commande IA globale",
        });
        return false;
      } finally {
        setAiCommandRunning(false);
        setBusy(false);
      }
    },
    [
      activeInterviewRow,
      aiCommandRunning,
      allItems,
      applyItemsUpdate,
      batch,
      busy,
      isDemoMode,
      loadMatrix,
      onRefreshBatch,
      promptColumnKey,
      promptScope,
      username,
    ]
  );

  const handleReanalyzeBatch = useCallback(
    async (overridePrompt?: string): Promise<boolean> => {
      if (!batch || busy) return false;
      const savedPrompt = window.localStorage.getItem(`askia_qc_prompt_${batch.survey_id}`) ?? "";
      const effectivePrompt = (overridePrompt ?? savedPrompt).trim();
      if (overridePrompt !== undefined) {
        if (effectivePrompt) {
          window.localStorage.setItem(`askia_qc_prompt_${batch.survey_id}`, effectivePrompt);
        } else {
          window.localStorage.removeItem(`askia_qc_prompt_${batch.survey_id}`);
        }
      }
      setBusy(true);
      setBanner({
        type: "info",
        message: effectivePrompt
          ? "Lancement de l'analyse IA avec vos consignes personnalisées..."
          : "Lancement de l'analyse IA en arrière-plan...",
      });
      try {
        await qcApi.reanalyzeBatch(
          username,
          batch.batch_id,
          true,
          false,
          effectivePrompt || null
        );
        await onRefreshBatch(batch.batch_id);
        return true;
      } catch (err) {
        setBanner({
          type: "error",
          message: err instanceof Error ? err.message : "Erreur lors de la ré-analyse IA",
        });
        return false;
      } finally {
        setBusy(false);
      }
    },
    [batch, busy, onRefreshBatch, username]
  );

  const handleRetryAIErrors = async () => {
    if (!batch) return;
    setBusy(true);
    setBanner({ type: "info", message: "Relance de l'analyse IA sur les erreurs uniquement..." });
    try {
      const savedPrompt =
        window.localStorage.getItem(`askia_qc_prompt_${batch.survey_id}`)?.trim() || null;
      // force=false: only AI_ERROR items are re-analysed, human decisions are untouched
      await qcApi.reanalyzeBatch(username, batch.batch_id, false, false, savedPrompt);
      await onRefreshBatch(batch.batch_id);
    } catch (err) {
      setBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Erreur lors de la relance des erreurs IA",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshConflicts = async () => {
    if (!batch) return;
    setBusy(true);
    setBanner(null);
    try {
      const res = await qcApi.refreshConflicts(username, batch.batch_id);
      await loadMatrix(true);
      await onRefreshBatch(batch.batch_id);
      setBanner({
        type: res.unavailable_item_ids.length ? "info" : "success",
        message: res.message,
      });
    } catch (err) {
      setBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Erreur lors du rafraîchissement des conflits",
      });
    } finally {
      setBusy(false);
    }
  };

  const handlePushToAskia = async () => {
    if (!batch) return;
    setBusy(true);
    setBanner(null);
    try {
      const res: PushResult = await qcApi.pushBatch(username, batch.batch_id);
      await loadMatrix(true);
      await onRefreshBatch(batch.batch_id);
      setBanner({
        type: res.success ? "success" : "error",
        message: res.message,
        reminder: res.askia_sync_reminder,
      });
    } catch (err) {
      setBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Erreur lors du PUSH SQL",
      });
    } finally {
      setBusy(false);
    }
  };

  // Keyboard shortcuts: ArrowUp/Down, V (Approve), I (Reject)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isTyping =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if (!isActive || isTyping || editingItemId !== null) return;

      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (visibleFlatItems.length === 0) return;
        const idx = visibleFlatItems.findIndex((i) => i.item_id === activeItemId);
        const nextIdx =
          idx === -1
            ? 0
            : e.key === "ArrowDown"
            ? Math.min(visibleFlatItems.length - 1, idx + 1)
            : Math.max(0, idx - 1);
        setActiveItemId(visibleFlatItems[nextIdx].item_id);
      } else if (e.key === "v" || e.key === "V") {
        const current = visibleFlatItems.find((i) => i.item_id === activeItemId);
        if (current && current.review_status !== "PUSHED") {
          e.preventDefault();
          void handleDecideSingle(current, "APPROVED");
        }
      } else if (e.key === "i" || e.key === "I") {
        const current = visibleFlatItems.find((i) => i.item_id === activeItemId);
        if (current && current.review_status !== "PUSHED") {
          e.preventDefault();
          void handleDecideSingle(current, "REJECTED");
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    activeItemId,
    editingItemId,
    handleDecideSingle,
    isActive,
    visibleFlatItems,
  ]);

  const filteredPercent =
    allItems.length > 0 ? Math.round((totalFilteredItemCount / allItems.length) * 100) : 0;
  const approvedCount = allItems.filter((i) => i.review_status === "APPROVED").length;
  const conflictCount = allItems.filter((i) => i.review_status === "CONFLICT").length;
  const aiErrorCount = allItems.filter(
    (i) => i.ai_status === "AI_ERROR" && i.review_status === "UNREVIEWED"
  ).length;

  const activeInterviewLabel = useMemo(
    () => (activeInterviewRow ? getInterviewLabel(activeInterviewRow) : null),
    [activeInterviewRow, getInterviewLabel]
  );

  const handleChangePromptTarget = useCallback(
    (scope: PromptTargetScope, columnKey: string) => {
      setPromptScope(scope);
      setPromptColumnKey(columnKey);
    },
    []
  );

  return (
    <div className="flex flex-1 flex-col gap-3 p-4">
      {/* Zone B: Global AI Prompt Bar (isolated component to prevent table re-render lag) */}
      <GlobalAIPromptBar
        surveyId={surveyId}
        isDemoMode={isDemoMode}
        busy={busy}
        aiCommandRunning={aiCommandRunning}
        promptScope={promptScope}
        promptColumnKey={promptColumnKey}
        onChangeTarget={handleChangePromptTarget}
        controllableColumns={controllableColumns}
        activeInterviewLabel={activeInterviewLabel}
        inputRef={promptInputRef}
        onRunGlobalCommand={handleGlobalAICommand}
        onReanalyzeWithPrompt={handleReanalyzeBatch}
      />

      {/* In-flight AI progress banner */}
      {batch && (batch.status === "EXTRACTING" || batch.status === "ANALYZING_AI") && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-indigo-400/50 bg-indigo-950/60 px-3 py-2 text-xs text-indigo-100">
          <div className="flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-300" />
            <span>
              Analyse IA en cours en arrière-plan...{" "}
              <strong>
                {Math.max(0, batch.stats.total - batch.stats.pending)} / {batch.stats.total}
              </strong>{" "}
              verbatim(s) traité(s) (actualisation automatique).
            </span>
          </div>
        </div>
      )}

      {/* Feedback Banner */}
      {banner && (
        <div
          className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${
            banner.type === "error"
              ? "border-[#EF4444]/50 bg-[#3B1D22] text-rose-200"
              : banner.type === "success"
              ? "border-[#10B981]/50 bg-emerald-950/60 text-emerald-200"
              : "border-[#6366F1]/50 bg-indigo-950/50 text-indigo-200"
          }`}
        >
          <span>{banner.message}</span>
          <div className="flex items-center gap-3">
            {banner.reminder && (
              <span className="font-semibold text-amber-300">{banner.reminder}</span>
            )}
            {banner.type === "success" &&
              (banner.reminder || banner.message.includes("SIMULATION LOCALE")) &&
              batch && (
                <button
                  type="button"
                  onClick={() => onGoToHistory(batch.survey_id)}
                  className="font-semibold underline"
                >
                  Historique &amp; Rollback
                </button>
              )}
          </div>
        </div>
      )}

      {/* Main Split: Left (Bulk Bar + Grouped Table) + Right (Filtres & Raccourcis) */}
      <div className="flex flex-col gap-3 xl:flex-row">
        <div className="min-w-0 flex-1 space-y-3">
          {/* Zone C: Actions en masse */}
          <div className="rounded-xl border border-[#2A2F3D] bg-[#181B23] p-3">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                {isDemoMode && (
                  <span className="rounded bg-indigo-500/20 px-2 py-0.5 text-[10px] font-semibold text-indigo-300">
                    Aperçu Démo (SEED SD-10432 / SD-10433)
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {!isDemoMode && (
                  <button
                    type="button"
                    disabled={busy || batchStatus === "ANALYZING_AI"}
                    onClick={() => void handleReanalyzeBatch()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#6366F1]/50 bg-[#6366F1]/15 px-3 py-1.5 text-[11px] font-bold text-indigo-200 transition hover:bg-[#6366F1]/25 disabled:opacity-40"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${
                        busy || batchStatus === "ANALYZING_AI" ? "animate-spin" : ""
                      }`}
                    />
                    {batchStatus === "ANALYZING_AI"
                      ? "Analyse IA en cours..."
                      : "Relancer l'analyse IA"}
                  </button>
                )}

                {!isDemoMode && aiErrorCount > 0 && (
                  <button
                    type="button"
                    disabled={busy || batchStatus === "ANALYZING_AI"}
                    onClick={() => void handleRetryAIErrors()}
                    title="Relance l'IA uniquement sur les réponses dont l'analyse a échoué"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/60 bg-amber-500/15 px-3 py-1.5 text-[11px] font-bold text-amber-200 transition hover:bg-amber-500/25 disabled:opacity-40"
                  >
                    <RefreshCw className="h-3 w-3" />
                    Relancer les erreurs IA ({aiErrorCount})
                  </button>
                )}

                {!isDemoMode && conflictCount > 0 && (
                  <button
                    type="button"
                    disabled={busy || batchStatus === "ANALYZING_AI"}
                    onClick={() => void handleRefreshConflicts()}
                    title="Relit la valeur actuelle dans Askia pour chaque conflit et relance l'analyse IA"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/60 bg-rose-500/15 px-3 py-1.5 text-[11px] font-bold text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-40"
                  >
                    <RefreshCw className="h-3 w-3" />
                    Rafraîchir les conflits depuis Askia ({conflictCount})
                  </button>
                )}

                {!isDemoMode && (
                  <button
                    type="button"
                    disabled={busy || approvedCount === 0}
                    onClick={() => void handlePushToAskia()}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#10B981] px-3 py-1.5 text-[11px] font-bold text-[#0F1117] transition hover:brightness-110 disabled:opacity-40"
                  >
                    <Send className="h-3 w-3" />
                    {askiaReadOnly
                      ? `SIMULER EN LOCAL (SERVEUR INTACT) (${approvedCount})`
                      : `APPLIQUER DANS ASKIA SQL (${approvedCount})`}
                  </button>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
              <button
                type="button"
                disabled={busy || selectedIds.size === 0}
                onClick={() =>
                  void handleBulkDecide(
                    Array.from(selectedIds),
                    "use_ai_proposal",
                    `${selectedIds.size} verbatim(s) sélectionné(s) validé(s).`
                  )
                }
                className="rounded-lg border border-[#2A2F3D] bg-[#232734] px-3 py-2 text-xs font-bold text-gray-200 transition hover:border-gray-500 disabled:opacity-45"
              >
                VALIDER LA SÉLECTION ({selectedIds.size})
              </button>
              <button
                type="button"
                disabled={busy || selectedIds.size === 0}
                onClick={() =>
                  void handleBulkDecide(
                    Array.from(selectedIds),
                    "reject",
                    `${selectedIds.size} verbatim(s) sélectionné(s) rejeté(s).`
                  )
                }
                className="rounded-lg border border-[#EF4444]/35 bg-[#3B1D22] px-3 py-2 text-xs font-bold text-rose-200 transition hover:bg-[#4d242b] disabled:opacity-45"
              >
                REJETER SÉLECTIONNÉS ({selectedIds.size})
              </button>
            </div>
          </div>

          {/* Zone D: Grouped Multi-Interview Table (No horizontal scroll) */}
          <div className="overflow-hidden rounded-xl border border-[#2A2F3D] bg-[#181B23]">
            {loading ? (
              <div className="p-10 text-center text-sm text-gray-400">
                Chargement des interviews...
              </div>
            ) : groupedRows.length === 0 ? (
              <div className="space-y-3 p-10 text-center text-sm text-gray-300">
                <div>
                  {aiFilter === "INCORRECT_ONLY"
                    ? "Aucune erreur ni anomalie détectée par l'IA dans ce lot (les réponses sont identiques / propres)."
                    : "Aucun verbatim ne correspond aux filtres sélectionnés."}
                </div>
                <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
                  {aiFilter === "INCORRECT_ONLY" && allItems.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setAiFilter("ALL")}
                      className="rounded-lg border border-[#2A2F3D] bg-[#232734] px-3 py-1.5 font-semibold text-gray-200 hover:border-[#6366F1]"
                    >
                      Afficher toutes les réponses ({allItems.length})
                    </button>
                  )}
                  {!isDemoMode && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleReanalyzeBatch()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#6366F1] px-3 py-1.5 font-semibold text-white hover:brightness-110 disabled:opacity-40"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                      Relancer l&apos;analyse IA
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <table className="w-full table-fixed border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[#2A2F3D] bg-[#13161D] text-[10px] font-bold uppercase tracking-wider text-gray-400">
                    <th className="w-[21%] border-r border-[#2A2F3D] px-3 py-2.5">SEED</th>
                    <th className="w-[14%] border-r border-[#2A2F3D] px-3 py-2.5">SECTION</th>
                    <th className="w-[25%] border-r border-[#2A2F3D] px-3 py-2.5">
                      DONNÉE BRUTE (Originale)
                    </th>
                    <th className="w-[27%] border-r border-[#2A2F3D] px-3 py-2.5">
                      CORRECTION IA / RECODAGE
                    </th>
                    <th className="w-[13%] px-3 py-2.5 text-center">
                      STATUT / ACTION RAPIDE
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#2A2F3D]">
                  {pagedGroupedRows.map((row, rIdx) => {
                    const isOk = row.global_status === "OK";
                    const rowItemIds = row.orderedItems.map((o) => o.item.item_id);
                    const interviewLabel = getInterviewLabel(row);
                    const profileText = isDemoMode
                      ? DEMO_INTERVIEW_PROFILES[row.interview_id] ?? ""
                      : `${row.orderedItems.length} question(s) ouverte(s)`;

                    return (
                      <Fragment key={row.interview_id}>
                        {rIdx > 0 && (
                          <tr aria-hidden="true" className="h-3 bg-[#0B0D12]">
                            <td
                              colSpan={5}
                              className="border-y-2 border-[#383F52] bg-[#0B0D12] p-0"
                            />
                          </tr>
                        )}
                        {row.orderedItems.map((entry, idx) => {
                          const it = entry.item;
                          const isActive = activeItemId === it.item_id;
                          const isChecked = selectedIds.has(it.item_id);
                          const isEditing = editingItemId === it.item_id;
                          const displayCorrection =
                            it.human_final_text ?? it.ai_proposed_text ?? it.raw_text;
                          const lines = displayCorrection.split("\n");

                          return (
                            <tr
                              key={it.item_id}
                              onClick={() => {
                                if (activeItemId !== it.item_id) setActiveItemId(it.item_id);
                              }}
                              className={isActive ? "ring-1 ring-inset ring-[#6366F1]" : ""}
                            >
                              {/* Merged SEED / Interview cell */}
                              {idx === 0 && (
                                <td
                                  rowSpan={row.orderedItems.length}
                                  className="border-r border-[#2A2F3D] bg-[#161922] px-3 py-3 align-top"
                                >
                                  <div className="space-y-2.5">
                                    <div>
                                      <div className="break-words text-sm font-bold text-white">
                                        {interviewLabel}
                                      </div>
                                      <div className="text-[11px] text-gray-400">
                                        {profileText}
                                      </div>
                                    </div>

                                    {isOk ? (
                                      <div className="space-y-2">
                                        <div className="inline-block rounded-md border border-[#10B981]/40 bg-[#10B981]/15 px-2 py-1 text-[10px] font-bold text-[#10B981]">
                                          ✅ {row.global_summary}
                                        </div>
                                        <button
                                          type="button"
                                          disabled={busy}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            void handleBulkDecide(
                                              rowItemIds,
                                              "use_ai_proposal",
                                              `${interviewLabel} validée.`
                                            );
                                          }}
                                          className="w-full rounded-lg border border-[#2A2F3D] bg-[#232734] px-2.5 py-1.5 text-[11px] font-semibold text-gray-100 transition hover:border-[#10B981]/60 hover:text-white"
                                        >
                                          Valider toute l&apos;interview
                                        </button>
                                      </div>
                                    ) : (
                                      <div className="space-y-2">
                                        <div className="inline-block rounded-md border border-[#EF4444]/40 bg-[#EF4444]/15 px-2 py-1 text-[10px] font-bold text-rose-300">
                                          🚨 {row.global_summary}
                                        </div>
                                        <button
                                          type="button"
                                          disabled={busy}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            void handleBulkDecide(
                                              rowItemIds,
                                              "reject",
                                              `${interviewLabel} rejetée.`
                                            );
                                          }}
                                          className="w-full rounded-lg border border-[#EF4444]/60 bg-[#3B1D22] px-2.5 py-1.5 text-[11px] font-semibold text-rose-200 transition hover:bg-[#4e242b]"
                                        >
                                          Rejeter l&apos;interview
                                        </button>
                                      </div>
                                    )}
                                  </div>
                                </td>
                              )}

                          {/* SECTION */}
                          <td className="border-r border-[#2A2F3D] bg-[#181B23] px-3 py-3 align-top">
                            <div className="flex items-start gap-2">
                              <input
                                type="checkbox"
                                checked={isChecked}
                                onClick={(e) => e.stopPropagation()}
                                onChange={() => {
                                  setSelectedIds((prev) => {
                                    const next = new Set(prev);
                                    if (next.has(it.item_id)) next.delete(it.item_id);
                                    else next.add(it.item_id);
                                    return next;
                                  });
                                }}
                                className="mt-0.5 h-3.5 w-3.5 rounded border-gray-600 bg-[#0F1117] text-[#6366F1]"
                              />
                              <div className="min-w-0">
                                <div className="break-words font-bold text-white">
                                  {entry.shortcut}
                                </div>
                                {it.loop_iteration !== null && it.loop_iteration > 1 && (
                                  <div className="text-[10px] text-gray-400">
                                    Itér. {it.loop_iteration}
                                  </div>
                                )}
                              </div>
                            </div>
                          </td>

                          {/* DONNÉE BRUTE (Originale) - Pale rose #FDE8E8 + black text */}
                          <td className="border-r border-[#2A2F3D] bg-[#FDE8E8] px-3 py-3 align-top text-[#111827]">
                            <div className="flex items-start justify-between gap-2">
                              <span className="break-words text-xs font-medium leading-snug">
                                {it.raw_text}
                              </span>
                              <Pencil className="mt-0.5 h-3 w-3 shrink-0 text-gray-500/70" />
                            </div>
                          </td>

                          {/* CORRECTION IA / RECODAGE - Pale mint #DCFCE7 + black text + inline edit */}
                          <td
                            onDoubleClick={(e) => {
                              e.stopPropagation();
                              setEditingItemId(it.item_id);
                            }}
                            className="border-r border-[#2A2F3D] bg-[#DCFCE7] px-3 py-3 align-top text-[#111827]"
                          >
                            {isEditing ? (
                              <InlineCellEditor
                                initialValue={displayCorrection}
                                onCancel={() => setEditingItemId(null)}
                                onSave={(val) => void handleDecideSingle(it, "APPROVED", val)}
                              />
                            ) : (
                              <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0 space-y-1 break-words text-xs leading-snug">
                                  <div>{lines[0]}</div>
                                  {lines.slice(1).map((extra, lIdx) => (
                                    <div key={lIdx} className="font-bold text-[#065F46]">
                                      {extra}
                                    </div>
                                  ))}
                                  <div className="pt-0.5 text-[10px] font-medium">
                                    {it.human_final_text !== null &&
                                    it.human_final_text !== (it.ai_proposed_text ?? it.raw_text) ? (
                                      <span className="text-indigo-900">
                                        ✏️ Modifié manuellement
                                      </span>
                                    ) : it.ai_status === "PENDING" ? (
                                      <span className="text-amber-800">
                                        ⏳ Analyse IA en attente
                                      </span>
                                    ) : it.review_status === "CONFLICT" ? (
                                      <span className="text-rose-900">
                                        ⛔ Conflit : valeur modifiée dans Askia depuis
                                        l&apos;extraction — rafraîchir avant de valider
                                      </span>
                                    ) : it.ai_status === "AI_ERROR" ? (
                                      <span className="text-amber-900">
                                        ⚠ Erreur IA : {it.ai_reason || "analyse indisponible"}
                                      </span>
                                    ) : it.ai_status === "SEMANTIC_ANOMALY" ? (
                                      <span className="text-rose-800">
                                        ⚠ Anomalie IA : {it.ai_reason || "À vérifier"}
                                      </span>
                                    ) : it.ai_status === "ORTHO_FIX" ||
                                      (it.ai_proposed_text !== null &&
                                        it.ai_proposed_text !== it.raw_text) ? (
                                      <span className="text-emerald-900">
                                        ✨ Proposition IA
                                        {it.ai_reason ? ` — ${it.ai_reason}` : ""}
                                      </span>
                                    ) : (
                                      <span className="text-emerald-800/75">
                                        ✓ Aucune faute détectée (identique)
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  title="Éditer manuellement"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setEditingItemId(it.item_id);
                                  }}
                                  className="shrink-0 rounded p-0.5 text-gray-600 hover:bg-emerald-200 hover:text-gray-900"
                                >
                                  <Pencil className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            )}
                          </td>

                          {/* STATUT / ACTION RAPIDE */}
                          <td className="bg-[#181B23] px-2.5 py-2.5 align-middle">
                            <div className="flex flex-col gap-1.5">
                              <button
                                type="button"
                                disabled={busy || it.review_status === "PUSHED"}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleDecideSingle(it, "APPROVED");
                                }}
                                className={`inline-flex w-full items-center justify-center gap-1 rounded-md border px-2 py-1 text-[11px] font-semibold transition ${
                                  it.review_status === "APPROVED" ||
                                  it.review_status === "PUSHED"
                                    ? "border-[#10B981] bg-[#10B981]/25 text-[#10B981]"
                                    : "border-[#2A2F3D] bg-[#232734] text-gray-200 hover:border-[#10B981]/70 hover:bg-[#10B981]/15 hover:text-white"
                                }`}
                              >
                                {it.review_status === "APPROVED" && (
                                  <Check className="h-3 w-3" />
                                )}
                                Approuver [V]
                              </button>
                              <button
                                type="button"
                                disabled={busy || it.review_status === "PUSHED"}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleDecideSingle(it, "REJECTED");
                                }}
                                className={`w-full rounded-md border px-2 py-1 text-[11px] font-semibold transition ${
                                  it.review_status === "REJECTED"
                                    ? "border-[#EF4444] bg-[#EF4444]/30 text-rose-200"
                                    : "border-[#EF4444]/30 bg-[#3B1D22] text-rose-200 hover:border-[#EF4444] hover:bg-[#4e242b]"
                                }`}
                              >
                                Rejeter [I]
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            )}
            {groupedRows.length > INTERVIEWS_PER_PAGE && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#2A2F3D] bg-[#13161D] px-3 py-2 text-xs text-gray-300">
                <span>
                  Page <strong>{safePage + 1}</strong> / {totalPages} •{" "}
                  {groupedRows.length} interview(s) ({totalFilteredItemCount} question(s))
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={safePage === 0}
                    onClick={() => setCurrentPage((p) => Math.max(0, p - 1))}
                    className="rounded border border-[#2A2F3D] bg-[#232734] px-2.5 py-1 text-[11px] font-semibold hover:border-[#6366F1] disabled:opacity-40"
                  >
                    Précédent
                  </button>
                  <button
                    type="button"
                    disabled={safePage >= totalPages - 1}
                    onClick={() => setCurrentPage((p) => Math.min(totalPages - 1, p + 1))}
                    className="rounded border border-[#2A2F3D] bg-[#232734] px-2.5 py-1 text-[11px] font-semibold hover:border-[#6366F1] disabled:opacity-40"
                  >
                    Suivant
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Right Fixed Sidebar: Filtres (~260px) */}
        <aside className="w-full shrink-0 space-y-3 rounded-xl border border-[#2A2F3D] bg-[#181B23] p-3.5 xl:w-[260px]">
          <div className="flex items-center justify-between border-b border-[#2A2F3D] pb-2">
            <h3 className="text-xs font-bold text-white">Filtres</h3>
            <span className="text-xs font-bold text-gray-300">{filteredPercent}%</span>
          </div>

          <div className="space-y-2">
            <label className="block text-[11px] font-semibold text-gray-400">
              Sélecteur de Question
            </label>
            <select
              value={questionFilter}
              onChange={(e) => setQuestionFilter(e.target.value)}
              className="w-full rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-2.5 py-2 text-xs text-gray-200 focus:border-[#6366F1] focus:outline-none"
            >
              <option value="ALL">Toutes les questions ({allItems.length})</option>
              {controllableColumns.map((col) => (
                <option key={col.column_key} value={col.column_key}>
                  {col.shortcut}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => {
                if (questionFilter !== "ALL") {
                  setPromptScope("QUESTION");
                  setPromptColumnKey(questionFilter);
                } else {
                  setPromptScope("ALL");
                }
                promptInputRef.current?.focus();
              }}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-gradient-to-r from-[#7C3AED] to-[#6366F1] px-3 py-2 text-xs font-semibold text-white shadow-sm transition hover:brightness-110"
            >
              <Pencil className="h-3.5 w-3.5" />
              Édition manuelle / IA sur cette question
            </button>
          </div>

          <div className="space-y-1.5 border-t border-[#2A2F3D] pt-3">
            <label className="block text-[11px] font-semibold text-gray-400">
              Affichage IA
            </label>
            <select
              value={aiFilter}
              onChange={(e) => setAiFilter(e.target.value as AIFilter)}
              className="w-full rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-2.5 py-2 text-xs text-gray-200 focus:border-[#6366F1] focus:outline-none"
            >
              <option value="INCORRECT_ONLY">
                Incorrectes &amp; propositions IA ({actionableItems.length})
              </option>
              <option value="ALL">Toutes les réponses ({allItems.length})</option>
            </select>
          </div>

          <div className="space-y-1.5 border-t border-[#2A2F3D] pt-3">
            <label className="block text-[11px] font-semibold text-gray-400">
              Statut de revue
            </label>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
              className="w-full rounded-lg border border-[#2A2F3D] bg-[#0F1117] px-2.5 py-2 text-xs text-gray-200 focus:border-[#6366F1] focus:outline-none"
            >
              <option value="ALL">Tous les statuts</option>
              <option value="UNREVIEWED">À relire</option>
              <option value="APPROVED">Seulement valides</option>
              <option value="CONFLICT">Conflits</option>
              <option value="REJECTED">Rejetés</option>
            </select>
          </div>
        </aside>
      </div>
    </div>
  );
}

const InlineCellEditor = memo(function InlineCellEditor({
  initialValue,
  onCancel,
  onSave,
}: {
  initialValue: string;
  onCancel: () => void;
  onSave: (value: string) => void;
}) {
  const [draft, setDraft] = useState(initialValue);

  return (
    <div className="space-y-1.5" onClick={(e) => e.stopPropagation()}>
      <textarea
        autoFocus
        rows={3}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        className="w-full rounded border border-emerald-700 bg-white p-1.5 text-xs text-[#111827] focus:outline-none"
      />
      <div className="flex justify-end gap-1.5">
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-gray-400 bg-white px-2 py-0.5 text-[11px] font-medium text-gray-700"
        >
          Annuler
        </button>
        <button
          type="button"
          onClick={() => onSave(draft)}
          className="rounded bg-emerald-700 px-2.5 py-0.5 text-[11px] font-semibold text-white"
        >
          Enregistrer
        </button>
      </div>
    </div>
  );
});
