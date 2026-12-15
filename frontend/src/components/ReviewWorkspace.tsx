"use client";

import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Inbox,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Send,
  X,
} from "lucide-react";
import { DiffViewer } from "@/components/DiffViewer";
import { GlobalAIPromptBar, type PromptTargetScope } from "@/components/GlobalAIPromptBar";
import {
  Badge,
  type BadgeTone,
  Banner,
  type BannerTone,
  BatchStatusBadge,
  Button,
  Card,
  EmptyState,
  ProgressBar,
  Stat,
  formatDate,
  inputClass,
} from "@/components/ui";
import {
  AI_COMMAND_MAX_LENGTH,
  buildSaisieCommand,
  extractSaisieInstructions,
} from "@/lib/aiInstructions";
import { qcApi } from "@/lib/api";
import type { Batch, BatchMatrix, PrecodedQuestion, QCItem } from "@/lib/types";
import { RecodeModal } from "@/components/RecodeModal";
import { suggestModalities } from "@/lib/coding";

interface ReviewWorkspaceProps {
  username: string;
  batch: Batch | null;
  batches: Batch[];
  onSelectBatch: (batchId: number) => void;
  askiaReadOnly?: boolean;
  /** Write each validation to Askia right away (allow-listed test study). */
  autoPush?: boolean;
  isActive?: boolean;
  onRefreshBatch: (batchId: number) => Promise<void>;
  onGoToHistory: (surveyId: number) => void;
  onGoToExtract: () => void;
  onBatchUpdated: (batch: Batch) => void;
}

type StatusFilter = "ALL" | "UNREVIEWED" | "APPROVED" | "REJECTED" | "PUSHED" | "CONFLICT";
type DisplayFilter = "TO_PROCESS" | "ALL";

const EMPTY_MATRIX: BatchMatrix = { batch_id: 0, columns: [], rows: [] };
const INTERVIEWS_PER_PAGE = 40;

const REVIEW_STATUS: Record<QCItem["review_status"], { label: string; tone: BadgeTone }> = {
  UNREVIEWED: { label: "À relire", tone: "neutral" },
  APPROVED: { label: "Validée", tone: "success" },
  REJECTED: { label: "Rejetée", tone: "neutral" },
  PUSHED: { label: "Envoyée", tone: "brand" },
  CONFLICT: { label: "Conflit", tone: "danger" },
};

/** Answers that need a human look: AI found something, or the text was changed. */
function needsReview(it: QCItem): boolean {
  if (
    it.ai_status === "SEMANTIC_ANOMALY" ||
    it.ai_status === "AI_ERROR" ||
    it.review_status === "CONFLICT" ||
    // After a real send the text becomes the new reference: keep the answer in view
    it.review_status === "PUSHED"
  ) {
    return true;
  }
  // A rejection resets the text to the original: still counted, so progress stays stable.
  const raw = it.raw_text.trim();
  const proposed = (it.ai_proposed_text ?? it.raw_text).trim();
  const human = it.human_final_text?.trim();
  return proposed !== raw || (human !== undefined && human !== raw);
}

function isDecided(it: QCItem): boolean {
  return it.review_status === "APPROVED" || it.review_status === "REJECTED" || it.review_status === "PUSHED";
}

/** No quick validate/reject or bulk action: sent answers and conflicts. */
function isLockedForDecision(it: QCItem): boolean {
  return it.review_status === "PUSHED" || it.review_status === "CONFLICT";
}

/** The text can still be edited (a sent answer is re-sent with the new text). */
function isEditable(it: QCItem): boolean {
  return it.review_status !== "CONFLICT";
}

export function ReviewWorkspace({
  username,
  batch,
  batches,
  onSelectBatch,
  askiaReadOnly = true,
  autoPush = false,
  isActive = true,
  onRefreshBatch,
  onGoToHistory,
  onGoToExtract,
  onBatchUpdated,
}: ReviewWorkspaceProps) {
  const [matrix, setMatrix] = useState<BatchMatrix>(EMPTY_MATRIX);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [activeItemId, setActiveItemId] = useState<number | null>(null);
  const [editingItemId, setEditingItemId] = useState<number | null>(null);

  const [promptScope, setPromptScope] = useState<PromptTargetScope>("ALL");
  const [promptColumnKey, setPromptColumnKey] = useState("");
  const promptInputRef = useRef<HTMLInputElement | null>(null);

  const [questionFilter, setQuestionFilter] = useState("ALL");
  const [displayFilter, setDisplayFilter] = useState<DisplayFilter>("TO_PROCESS");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("ALL");
  const [currentPage, setCurrentPage] = useState(0);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [aiCommandRunning, setAiCommandRunning] = useState(false);
  const [banner, setBanner] = useState<{
    tone: BannerTone;
    message: string;
    reminder?: string | null;
    showHistoryLink?: boolean;
  } | null>(null);

  const batchId = batch?.batch_id ?? null;
  const batchStatus = batch?.status ?? null;
  const isAnalyzing = batchStatus === "ANALYZING_AI" || batchStatus === "EXTRACTING";
  const prevBatchStatusRef = useRef<string | null>(null);
  const rowRefs = useRef(new Map<number, HTMLTableRowElement>());

  useEffect(() => {
    setCurrentPage(0);
  }, [batchId, questionFilter, displayFilter, statusFilter]);

  // Interviews folded by the reviewer (header row only); reset when the batch changes
  const [collapsedInterviews, setCollapsedInterviews] = useState<Set<number>>(new Set());
  useEffect(() => {
    setCollapsedInterviews(new Set());
  }, [batchId]);
  const toggleInterview = useCallback((interviewId: number) => {
    setCollapsedInterviews((prev) => {
      const next = new Set(prev);
      if (next.has(interviewId)) next.delete(interviewId);
      else next.add(interviewId);
      return next;
    });
  }, []);

  useEffect(() => {
    setSelectedIds(new Set());
    setEditingItemId(null);
    setBanner(null);
    setQuestionFilter("ALL");
  }, [batchId]);

  const [precodedQuestions, setPrecodedQuestions] = useState<Record<string, PrecodedQuestion>>({});
  const [recodingItem, setRecodingItem] = useState<QCItem | null>(null);

  useEffect(() => {
    setRecodingItem(null);
    if (batchId === null) {
      setPrecodedQuestions({});
      return;
    }
    let cancelled = false;
    qcApi
      .listPrecodedQuestions(username, batchId)
      .then((list) => {
        if (!cancelled) setPrecodedQuestions(Object.fromEntries(list.map((q) => [q.question_shortcut, q])));
      })
      .catch(() => {
        if (!cancelled) setPrecodedQuestions({});
      });
    return () => {
      cancelled = true;
    };
  }, [batchId, username]);

  const loadMatrix = useCallback(
    async (silent = false) => {
      if (batchId === null) {
        setMatrix(EMPTY_MATRIX);
        return;
      }
      if (!silent) setLoading(true);
      try {
        setMatrix(await qcApi.getBatchMatrix(username, batchId));
      } catch (err) {
        setBanner({
          tone: "error",
          message: err instanceof Error ? err.message : "Erreur de chargement du lot",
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

  // Reload once the background analysis finishes
  useEffect(() => {
    const prev = prevBatchStatusRef.current;
    prevBatchStatusRef.current = batchStatus;
    if ((prev === "EXTRACTING" || prev === "ANALYZING_AI") && batchStatus === "READY_FOR_REVIEW") {
      void loadMatrix(true);
      setBanner({ tone: "success", message: "Analyse IA terminée : les propositions sont à jour." });
    }
  }, [batchStatus, loadMatrix]);

  // Auto-push: debounced and serialized so two pushes never race on the same answers
  const pushTimerRef = useRef<number | null>(null);
  const pushInFlightRef = useRef(false);
  const pushAgainRef = useRef(false);

  const runAutoPush = useCallback(async () => {
    if (batchId === null) return;
    if (pushInFlightRef.current) {
      pushAgainRef.current = true;
      return;
    }
    pushInFlightRef.current = true;
    try {
      const res = await qcApi.pushBatch(username, batchId);
      if (res.pushed_count > 0 || !res.success) {
        await loadMatrix(true);
        setBanner({
          tone: res.success ? "success" : "error",
          message: res.success
            ? `${res.pushed_count} correction(s) écrite(s) dans Askia.`
            : res.message,
          reminder: res.askia_sync_reminder,
          showHistoryLink: res.success,
        });
      }
      await onRefreshBatch(batchId);
    } catch (err) {
      setBanner({
        tone: "error",
        message: err instanceof Error ? err.message : "Erreur lors de l'écriture dans Askia",
      });
    } finally {
      pushInFlightRef.current = false;
      if (pushAgainRef.current) {
        pushAgainRef.current = false;
        void runAutoPush();
      }
    }
  }, [batchId, loadMatrix, onRefreshBatch, username]);

  const scheduleAutoPush = useCallback(() => {
    if (!autoPush) return;
    if (pushTimerRef.current !== null) window.clearTimeout(pushTimerRef.current);
    pushTimerRef.current = window.setTimeout(() => {
      pushTimerRef.current = null;
      void runAutoPush();
    }, 700);
  }, [autoPush, runAutoPush]);

  useEffect(
    () => () => {
      if (pushTimerRef.current !== null) window.clearTimeout(pushTimerRef.current);
    },
    []
  );

  const applyItemsUpdate = useCallback((updated: QCItem[]) => {
    const byId = new Map(updated.map((u) => [u.item_id, u]));
    setMatrix((prev) => ({
      ...prev,
      rows: prev.rows.map((row) => {
        const cells: Record<string, QCItem[]> = {};
        for (const [k, list] of Object.entries(row.cells)) {
          cells[k] = list.map((c) => byId.get(c.item_id) ?? c);
        }
        return { ...row, cells };
      }),
    }));
  }, []);

  const columns = useMemo(
    () => matrix.columns.filter((c) => !c.is_seed && !c.shortcut.toLowerCase().includes("seed")),
    [matrix.columns]
  );
  const columnKeys = useMemo(() => new Set(columns.map((c) => c.column_key)), [columns]);

  const allItems = useMemo(
    () =>
      matrix.rows.flatMap((r) =>
        Object.entries(r.cells)
          .filter(([k]) => columnKeys.has(k))
          .flatMap(([, list]) => list)
      ),
    [columnKeys, matrix.rows]
  );
  const toReviewItems = useMemo(() => allItems.filter(needsReview), [allItems]);

  const groupedRows = useMemo(
    () =>
      matrix.rows
        .map((row) => {
          const items: { shortcut: string; item: QCItem }[] = [];
          for (const col of columns) {
            for (const it of row.cells[col.column_key] ?? []) {
              if (displayFilter === "TO_PROCESS" && !needsReview(it)) continue;
              if (questionFilter !== "ALL" && col.column_key !== questionFilter) continue;
              if (statusFilter !== "ALL" && it.review_status !== statusFilter) continue;
              items.push({ shortcut: col.shortcut, item: it });
            }
          }
          return { ...row, items };
        })
        .filter((r) => r.items.length > 0),
    [columns, displayFilter, matrix.rows, questionFilter, statusFilter]
  );

  const totalPages = Math.max(1, Math.ceil(groupedRows.length / INTERVIEWS_PER_PAGE));
  const page = Math.min(currentPage, totalPages - 1);
  const pagedRows = useMemo(
    () => groupedRows.slice(page * INTERVIEWS_PER_PAGE, (page + 1) * INTERVIEWS_PER_PAGE),
    [groupedRows, page]
  );
  // Folded interviews are skipped by keyboard navigation and "select all"
  const visibleItems = useMemo(
    () =>
      pagedRows
        .filter((r) => !collapsedInterviews.has(r.interview_id))
        .flatMap((r) => r.items.map((o) => o.item)),
    [collapsedInterviews, pagedRows]
  );
  const allPageCollapsed =
    pagedRows.length > 0 && pagedRows.every((r) => collapsedInterviews.has(r.interview_id));
  const filteredItemCount = useMemo(
    () => groupedRows.reduce((acc, r) => acc + r.items.length, 0),
    [groupedRows]
  );

  const activeInterviewRow = useMemo(() => {
    const found = visibleItems.find((it) => it.item_id === activeItemId);
    if (!found) return null;
    return matrix.rows.find((r) => r.interview_id === found.interview_id) ?? null;
  }, [activeItemId, matrix.rows, visibleItems]);

  const interviewLabel = (row: { interview_id: number; seed_value?: string | null }) =>
    row.seed_value?.trim() ? `SEED ${row.seed_value.trim()}` : `Interview #${row.interview_id}`;

  useEffect(() => {
    if (visibleItems.length === 0) {
      setActiveItemId(null);
    } else if (!visibleItems.some((it) => it.item_id === activeItemId)) {
      setActiveItemId(visibleItems[0].item_id);
    }
  }, [activeItemId, visibleItems]);

  useEffect(() => {
    if (activeItemId !== null && isActive) {
      rowRefs.current.get(activeItemId)?.scrollIntoView({ block: "nearest" });
    }
  }, [activeItemId, isActive]);

  /* -------------------------------- actions -------------------------------- */

  const showError = (err: unknown, fallback: string) =>
    setBanner({ tone: "error", message: err instanceof Error ? err.message : fallback });

  const handleRecode = async (item: QCItem, codeIds: number[]) => {
    setBusy(true);
    try {
      await qcApi.recodeItem(username, item.item_id, codeIds);
      setRecodingItem(null);
      setBanner({
        tone: "success",
        message: precodedQuestions[item.question_shortcut]?.simulated
          ? "[SIMULATION — ASKIA INTACT] Codage enregistré dans la base tampon uniquement."
          : "Codage rectifié et écrit dans Askia.",
      });
    } catch (err) {
      setRecodingItem(null);
      showError(err, "Rectification du codage impossible");
    } finally {
      await loadMatrix(true);
      setBusy(false);
    }
  };

  const handleDecideSingle = useCallback(
    async (item: QCItem, decision: "APPROVED" | "REJECTED", finalText?: string) => {
      // A sent answer only accepts a new edited text (re-sent to Askia)
      const isResend = item.review_status === "PUSHED" && decision === "APPROVED" && finalText !== undefined;
      if (isLockedForDecision(item) && !isResend) return;
      if (isResend && finalText.trim() === (item.human_final_text ?? item.raw_text).trim()) {
        setEditingItemId(null);
        return;
      }
      const chosen =
        decision === "APPROVED"
          ? finalText ?? item.human_final_text ?? item.ai_proposed_text ?? item.raw_text
          : item.raw_text;
      applyItemsUpdate([{ ...item, human_final_text: chosen, review_status: decision, reviewed_by: username }]);
      setEditingItemId(null);
      try {
        applyItemsUpdate([await qcApi.decideItem(username, item.item_id, decision, chosen)]);
        if (decision === "APPROVED" && autoPush) scheduleAutoPush();
        else if (batch) void onRefreshBatch(batch.batch_id);
      } catch (err) {
        applyItemsUpdate([item]);
        showError(err, "Erreur lors de l'enregistrement de la décision");
      }
    },
    [applyItemsUpdate, autoPush, batch, onRefreshBatch, scheduleAutoPush, username]
  );

  const handleBulkDecide = useCallback(
    async (itemIds: number[], mode: "use_ai_proposal" | "reject", successMsg: string) => {
      if (!batch || itemIds.length === 0) return;
      setBusy(true);
      try {
        const res = await qcApi.bulkDecide(username, batch.batch_id, itemIds, mode);
        applyItemsUpdate(res.items);
        setSelectedIds(new Set());
        await onRefreshBatch(batch.batch_id);
        setBanner({ tone: "success", message: successMsg });
        if (mode === "use_ai_proposal" && autoPush) scheduleAutoPush();
      } catch (err) {
        showError(err, "Erreur lors de l'action groupée");
      } finally {
        setBusy(false);
      }
    },
    [applyItemsUpdate, autoPush, batch, onRefreshBatch, scheduleAutoPush, username]
  );

  const handleGlobalAICommand = useCallback(
    async (instruction: string): Promise<boolean> => {
      if (!batch || instruction.length < 3) return false;
      setAiCommandRunning(true);
      setBusy(true);
      setBanner({ tone: "info", message: "Application de l'instruction IA…" });
      try {
        const res = await qcApi.runAICommand(username, batch.batch_id, {
          instruction,
          target_scope: promptScope,
          target_column_key: promptScope === "QUESTION" ? promptColumnKey || null : null,
          target_interview_id:
            promptScope === "INTERVIEW" && activeInterviewRow ? activeInterviewRow.interview_id : null,
        });
        if (res.items.length > 0) applyItemsUpdate(res.items);
        await Promise.all([loadMatrix(true), onRefreshBatch(batch.batch_id)]);
        setBanner({ tone: res.updated_count > 0 ? "success" : "info", message: res.message });
        return true;
      } catch (err) {
        showError(err, "Erreur lors de l'instruction IA");
        return false;
      } finally {
        setAiCommandRunning(false);
        setBusy(false);
      }
    },
    [activeInterviewRow, applyItemsUpdate, batch, loadMatrix, onRefreshBatch, promptColumnKey, promptScope, username]
  );

  const handleApplySaisieInstructions = useCallback(async (): Promise<boolean> => {
    let section: string | null = null;
    try {
      section = extractSaisieInstructions((await qcApi.getAiInstructions()).text ?? "");
    } catch (err) {
      showError(err, "Impossible de lire les Instructions IA");
      return false;
    }
    if (!section) {
      setBanner({
        tone: "warning",
        message:
          "Aucune section « ## Instructions de saisie » dans les Instructions IA (barre latérale). Ajoutez-la pour utiliser ce bouton.",
      });
      return false;
    }
    const command = buildSaisieCommand(section);
    if (command.length > AI_COMMAND_MAX_LENGTH) {
      setBanner({
        tone: "warning",
        message: `La section « Instructions de saisie » est trop longue (${section.length} caractères) : raccourcissez-la dans les Instructions IA.`,
      });
      return false;
    }
    return handleGlobalAICommand(command);
  }, [handleGlobalAICommand]);

  const reanalyze = useCallback(
    async (force: boolean, prompt: string | null, startMsg: string): Promise<boolean> => {
      if (!batch) return false;
      setBusy(true);
      setBanner({ tone: "info", message: startMsg });
      try {
        await qcApi.reanalyzeBatch(username, batch.batch_id, force, false, prompt);
        await onRefreshBatch(batch.batch_id);
        return true;
      } catch (err) {
        showError(err, "Erreur lors du lancement de l'analyse");
        return false;
      } finally {
        setBusy(false);
      }
    },
    [batch, onRefreshBatch, username]
  );

  const savedPrompt = () =>
    batch ? window.localStorage.getItem(`askia_qc_prompt_${batch.survey_id}`)?.trim() || null : null;

  const handleReanalyzeWithPrompt = useCallback(
    async (prompt: string) => {
      if (!batch) return false;
      const key = `askia_qc_prompt_${batch.survey_id}`;
      if (prompt.trim()) window.localStorage.setItem(key, prompt.trim());
      else window.localStorage.removeItem(key);
      return reanalyze(true, prompt.trim() || null, "Analyse IA relancée avec les nouvelles consignes…");
    },
    [batch, reanalyze]
  );

  const handleRestoreOriginal = useCallback(
    async (item: QCItem) => {
      if (
        !window.confirm(
          "Restaurer le texte d'origine de cette réponse ?" +
            (askiaReadOnly ? "" : "\nLa valeur sera réécrite dans Askia.")
        )
      ) {
        return;
      }
      setBusy(true);
      try {
        const res = await qcApi.rollbackCell(username, item.item_id, 0);
        await loadMatrix(true);
        if (batch) await onRefreshBatch(batch.batch_id);
        setBanner({
          tone: res.success ? "success" : "error",
          message: res.success ? "Texte d'origine restauré : la réponse est de nouveau à relire." : res.message,
          reminder: res.askia_sync_reminder,
        });
      } catch (err) {
        showError(err, "Restauration impossible");
      } finally {
        setBusy(false);
      }
    },
    [askiaReadOnly, batch, loadMatrix, onRefreshBatch, username]
  );

  const handleAssign = async (assignee: string | null) => {
    if (!batch) return;
    setBusy(true);
    try {
      onBatchUpdated(await qcApi.assignBatch(batch.batch_id, assignee));
      setBanner({
        tone: "success",
        message: assignee
          ? "Lot pris : il n'est plus visible par les autres relecteurs."
          : "Lot libéré : il redevient visible par tous les relecteurs.",
      });
    } catch (err) {
      showError(err, "Action impossible sur ce lot");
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
      await Promise.all([loadMatrix(true), onRefreshBatch(batch.batch_id)]);
      setBanner({ tone: res.unavailable_item_ids.length ? "warning" : "success", message: res.message });
    } catch (err) {
      showError(err, "Erreur lors du rafraîchissement des conflits");
    } finally {
      setBusy(false);
    }
  };

  const approvedCount = allItems.filter((i) => i.review_status === "APPROVED").length;
  const conflictCount = allItems.filter((i) => i.review_status === "CONFLICT").length;
  const aiErrorCount = allItems.filter(
    (i) => i.ai_status === "AI_ERROR" && i.review_status === "UNREVIEWED"
  ).length;
  const anomalyCount = allItems.filter((i) => i.ai_status === "SEMANTIC_ANOMALY").length;
  const decidedCount = toReviewItems.filter(isDecided).length;

  const handlePush = async () => {
    if (!batch || approvedCount === 0) return;
    if (
      !askiaReadOnly &&
      !window.confirm(
        `Écrire ${approvedCount} correction(s) validée(s) dans la base Askia de production ?\n` +
          "Chaque écriture reste réversible depuis l'historique."
      )
    ) {
      return;
    }
    setBusy(true);
    setBanner(null);
    try {
      const res = await qcApi.pushBatch(username, batch.batch_id);
      await Promise.all([loadMatrix(true), onRefreshBatch(batch.batch_id)]);
      setBanner({
        tone: res.success ? "success" : "error",
        message: res.message,
        reminder: res.askia_sync_reminder,
        showHistoryLink: res.success && res.pushed_count > 0,
      });
    } catch (err) {
      showError(err, "Erreur lors de l'envoi");
    } finally {
      setBusy(false);
    }
  };

  // Keyboard: ↑/↓ navigate, V validate, R reject, E edit
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const typing =
        t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
      if (!isActive || typing || editingItemId !== null || e.ctrlKey || e.metaKey || e.altKey) return;

      const idx = visibleItems.findIndex((i) => i.item_id === activeItemId);
      const current = idx >= 0 ? visibleItems[idx] : undefined;
      const key = e.key.toLowerCase();

      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        if (visibleItems.length === 0) return;
        e.preventDefault();
        const next =
          idx === -1 ? 0 : e.key === "ArrowDown" ? Math.min(visibleItems.length - 1, idx + 1) : Math.max(0, idx - 1);
        setActiveItemId(visibleItems[next].item_id);
      } else if (current && key === "e" && isEditable(current)) {
        e.preventDefault();
        setEditingItemId(current.item_id);
      } else if (current && !isLockedForDecision(current)) {
        if (key === "v") {
          e.preventDefault();
          void handleDecideSingle(current, "APPROVED");
        } else if (key === "r") {
          e.preventDefault();
          void handleDecideSingle(current, "REJECTED");
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeItemId, editingItemId, handleDecideSingle, isActive, visibleItems]);

  const handleChangePromptTarget = useCallback((scope: PromptTargetScope, columnKey: string) => {
    setPromptScope(scope);
    setPromptColumnKey(columnKey);
  }, []);

  const toggleSelected = (id: number) =>
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const selectableVisibleIds = visibleItems.filter((i) => !isLockedForDecision(i)).map((i) => i.item_id);
  const allVisibleSelected =
    selectableVisibleIds.length > 0 && selectableVisibleIds.every((id) => selectedIds.has(id));

  /* --------------------------------- render -------------------------------- */

  if (!batch) {
    return (
      <Card>
        <EmptyState
          icon={<Inbox className="h-5 w-5" />}
          title={batches.length > 0 ? "Aucun lot sélectionné" : "Aucun lot à relire"}
          description={
            batches.length > 0
              ? "Choisissez un lot à relire ou lancez une nouvelle extraction."
              : "Lancez une extraction pour analyser les réponses ouvertes d'une étude."
          }
          action={
            <div className="flex flex-wrap items-center justify-center gap-2">
              {batches.length > 0 && (
                <BatchSelect batches={batches} value={null} onChange={onSelectBatch} />
              )}
              <Button variant="primary" icon={<Plus className="h-4 w-4" />} onClick={onGoToExtract}>
                Nouvelle extraction
              </Button>
            </div>
          }
        />
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {recodingItem && precodedQuestions[recodingItem.question_shortcut] && (
        <RecodeModal
          item={recodingItem}
          question={precodedQuestions[recodingItem.question_shortcut]}
          busy={busy}
          onClose={() => setRecodingItem(null)}
          onSave={(codeIds) => void handleRecode(recodingItem, codeIds)}
        />
      )}
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-ink-900">{batch.survey_name}</h1>
            <BatchStatusBadge status={batch.status} />
            {autoPush && (
              <Badge tone="warning">Étude de test · chaque validation est écrite dans Askia</Badge>
            )}
            {batch.assigned_to === null ? (
              <Badge>Lot libre</Badge>
            ) : batch.assigned_to === username ? (
              <Badge tone="brand">Pris par vous</Badge>
            ) : (
              <Badge tone="violet">Pris par {batch.assigned_to}</Badge>
            )}
          </div>
          <p className="mt-1 text-sm text-ink-500">
            Lot #{batch.batch_id} · Étude #{batch.survey_id} · extrait par {batch.created_by} le{" "}
            {formatDate(batch.created_at)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <BatchSelect batches={batches} value={batch.batch_id} onChange={onSelectBatch} />
          {batch.assigned_to === null ? (
            <Button variant="primary" disabled={busy} onClick={() => void handleAssign(username)}>
              Prendre ce lot
            </Button>
          ) : batch.assigned_to === username ? (
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => void handleAssign(null)}
              title="Rendre le lot visible par les autres relecteurs"
            >
              Libérer
            </Button>
          ) : null}
          <Button
            variant={askiaReadOnly ? "secondary" : "success"}
            icon={<Send className="h-4 w-4" />}
            disabled={busy || approvedCount === 0}
            onClick={() => (autoPush ? void runAutoPush() : void handlePush())}
            title={
              askiaReadOnly
                ? "Mode lecture seule : les corrections sont enregistrées localement, Askia n'est pas modifié"
                : "Écrit les corrections validées dans la base Askia"
            }
          >
            {askiaReadOnly ? "Simuler l'envoi" : "Écrire dans Askia"} ({approvedCount})
          </Button>
        </div>
      </div>

      {/* KPIs */}
      <Card>
        <div className="grid grid-cols-2 gap-x-6 gap-y-4 p-5 sm:grid-cols-3 lg:grid-cols-[repeat(5,minmax(0,1fr))_minmax(0,1.6fr)]">
          <Stat label="Réponses extraites" value={allItems.length} />
          <Stat label="À traiter" value={toReviewItems.length} tone="warning" />
          <Stat label="Anomalies" value={anomalyCount} tone={anomalyCount > 0 ? "danger" : "default"} />
          <Stat
            label="Validées"
            value={approvedCount + allItems.filter((i) => i.review_status === "PUSHED").length}
            tone="success"
            hint="Validées en attente d'envoi + déjà envoyées"
          />
          <Stat
            label="Interviews à vérifier"
            value={batch.stats.incoherent_interviews ?? 0}
            hint="Incohérences détectées entre les réponses d'une même interview"
          />
          <div className="col-span-2 flex flex-col justify-center sm:col-span-3 lg:col-span-1">
            <div className="mb-1.5 flex justify-between text-xs text-ink-500">
              <span>Avancement de la relecture</span>
              <span className="tabular-nums">
                {decidedCount} / {toReviewItems.length}
              </span>
            </div>
            <ProgressBar value={decidedCount} max={toReviewItems.length} />
          </div>
        </div>
      </Card>

      {isAnalyzing && (
        <Banner tone="info">
          <span className="inline-flex items-center gap-2">
            <Loader2 className="h-4 w-4 animate-spin" />
            Analyse IA en cours : {Math.max(0, batch.stats.total - batch.stats.pending)} /{" "}
            {batch.stats.total} réponses traitées. La page se met à jour automatiquement.
          </span>
        </Banner>
      )}

      {(aiErrorCount > 0 || conflictCount > 0) && (
        <div className="space-y-2">
          {aiErrorCount > 0 && (
            <Banner
              tone="warning"
              actions={
                <Button
                  size="sm"
                  disabled={busy || isAnalyzing}
                  icon={<RefreshCw className="h-3.5 w-3.5" />}
                  onClick={() => void reanalyze(false, savedPrompt(), "Relance de l'IA sur les erreurs…")}
                >
                  Relancer l&apos;IA sur ces réponses
                </Button>
              }
            >
              {aiErrorCount} réponse(s) n&apos;ont pas pu être analysées par l&apos;IA.
            </Banner>
          )}
          {conflictCount > 0 && (
            <Banner
              tone="error"
              actions={
                <Button
                  size="sm"
                  disabled={busy || isAnalyzing}
                  icon={<RefreshCw className="h-3.5 w-3.5" />}
                  onClick={() => void handleRefreshConflicts()}
                >
                  Recharger depuis Askia
                </Button>
              }
            >
              {conflictCount} réponse(s) ont été modifiées dans Askia depuis l&apos;extraction et ne
              peuvent pas être envoyées en l&apos;état.
            </Banner>
          )}
        </div>
      )}

      {banner && (
        <Banner
          tone={banner.tone}
          onClose={() => setBanner(null)}
          actions={
            banner.showHistoryLink ? (
              <Button size="sm" variant="ghost" onClick={() => onGoToHistory(batch.survey_id)}>
                Voir l&apos;historique
              </Button>
            ) : undefined
          }
        >
          <p>{banner.message}</p>
          {banner.reminder && <p className="font-medium">{banner.reminder}</p>}
        </Banner>
      )}

      {/* AI instruction */}
      <Card className="p-4">
        <GlobalAIPromptBar
          surveyId={batch.survey_id}
          busy={busy || isAnalyzing}
          aiCommandRunning={aiCommandRunning}
          promptScope={promptScope}
          promptColumnKey={promptColumnKey}
          onChangeTarget={handleChangePromptTarget}
          controllableColumns={columns}
          activeInterviewLabel={
            activeInterviewRow ? `Interview active (${interviewLabel(activeInterviewRow)})` : null
          }
          inputRef={promptInputRef}
          onRunGlobalCommand={handleGlobalAICommand}
          onReanalyzeWithPrompt={handleReanalyzeWithPrompt}
          onApplySaisieInstructions={handleApplySaisieInstructions}
        />
      </Card>

      {/* Review table */}
      <Card>
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          <div className="inline-flex rounded-md border border-line p-0.5" role="group" aria-label="Affichage">
            {(
              [
                ["TO_PROCESS", `À traiter (${toReviewItems.length})`],
                ["ALL", `Toutes (${allItems.length})`],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setDisplayFilter(value)}
                aria-pressed={displayFilter === value}
                className={`rounded px-3 py-1 text-xs font-medium transition ${
                  displayFilter === value ? "bg-ink-900 text-white" : "text-ink-600 hover:bg-surface-100"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <select
            aria-label="Question"
            value={questionFilter}
            onChange={(e) => setQuestionFilter(e.target.value)}
            className={`${inputClass} h-8 w-auto max-w-56 text-xs`}
          >
            <option value="ALL">Toutes les questions</option>
            {columns.map((col) => (
              <option key={col.column_key} value={col.column_key}>
                {col.shortcut}
              </option>
            ))}
          </select>
          <select
            aria-label="Statut de relecture"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
            className={`${inputClass} h-8 w-auto text-xs`}
          >
            <option value="ALL">Tous les statuts</option>
            <option value="UNREVIEWED">À relire</option>
            <option value="APPROVED">Validées</option>
            <option value="REJECTED">Rejetées</option>
            <option value="PUSHED">Envoyées</option>
            <option value="CONFLICT">Conflits</option>
          </select>

          {pagedRows.length > 0 && (
            <Button
              size="sm"
              variant="ghost"
              icon={
                allPageCollapsed ? (
                  <ChevronsUpDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronsDownUp className="h-3.5 w-3.5" />
                )
              }
              onClick={() =>
                setCollapsedInterviews(
                  allPageCollapsed ? new Set() : new Set(pagedRows.map((r) => r.interview_id))
                )
              }
            >
              {allPageCollapsed ? "Tout déplier" : "Tout replier"}
            </Button>
          )}

          <div className="ml-auto flex items-center gap-2">
            {selectedIds.size > 0 ? (
              <>
                <span className="text-xs font-medium text-ink-700">
                  {selectedIds.size} sélectionnée(s)
                </span>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  icon={<Check className="h-3.5 w-3.5" />}
                  onClick={() =>
                    void handleBulkDecide(
                      Array.from(selectedIds),
                      "use_ai_proposal",
                      `${selectedIds.size} réponse(s) validée(s).`
                    )
                  }
                >
                  Valider
                </Button>
                <Button
                  size="sm"
                  disabled={busy}
                  icon={<X className="h-3.5 w-3.5" />}
                  onClick={() =>
                    void handleBulkDecide(
                      Array.from(selectedIds),
                      "reject",
                      `${selectedIds.size} réponse(s) rejetée(s) : texte original conservé.`
                    )
                  }
                >
                  Rejeter
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setSelectedIds(new Set())}>
                  Annuler
                </Button>
              </>
            ) : (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy || isAnalyzing}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={() => {
                  if (
                    window.confirm(
                      "Relancer l'analyse IA sur toutes les réponses non relues ? Les réponses déjà validées ou rejetées sont conservées."
                    )
                  ) {
                    void reanalyze(true, savedPrompt(), "Analyse IA relancée en arrière-plan…");
                  }
                }}
              >
                Relancer l&apos;analyse
              </Button>
            )}
          </div>
        </div>

        {loading ? (
          <p className="p-10 text-center text-sm text-ink-500">Chargement des réponses…</p>
        ) : groupedRows.length === 0 ? (
          <EmptyState
            icon={<Check className="h-5 w-5" />}
            title={
              displayFilter === "TO_PROCESS" && questionFilter === "ALL" && statusFilter === "ALL"
                ? isAnalyzing
                  ? "Analyse en cours…"
                  : "Rien à corriger dans ce lot"
                : "Aucune réponse ne correspond aux filtres"
            }
            description={
              displayFilter === "TO_PROCESS" && !isAnalyzing
                ? "L'IA n'a détecté ni faute ni anomalie sur les réponses affichées."
                : undefined
            }
            action={
              displayFilter === "TO_PROCESS" && allItems.length > 0 ? (
                <Button size="sm" onClick={() => setDisplayFilter("ALL")}>
                  Afficher toutes les réponses
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] table-fixed border-collapse text-left text-sm">
              <colgroup>
                <col className="w-10" />
                <col className="w-[14%]" />
                <col />
                <col />
                <col className="w-36" />
              </colgroup>
              <thead>
                <tr className="border-b border-line bg-surface-50 text-xs text-ink-500">
                  <th className="px-3 py-2.5">
                    <input
                      type="checkbox"
                      aria-label="Tout sélectionner sur la page"
                      checked={allVisibleSelected}
                      onChange={() =>
                        setSelectedIds(allVisibleSelected ? new Set() : new Set(selectableVisibleIds))
                      }
                      className="h-4 w-4 rounded border-slate-300 accent-brand-600"
                    />
                  </th>
                  <th className="px-3 py-2.5 font-medium">Question</th>
                  <th className="px-3 py-2.5 font-medium">Réponse originale</th>
                  <th className="px-3 py-2.5 font-medium">Correction proposée</th>
                  <th className="px-3 py-2.5 text-right font-medium">Décision</th>
                </tr>
              </thead>
              <tbody>
                {pagedRows.map((row) => {
                  const rowIds = row.items.filter((o) => !isLockedForDecision(o.item)).map((o) => o.item.item_id);
                  const label = interviewLabel(row);
                  const collapsed = collapsedInterviews.has(row.interview_id);
                  return (
                    <Fragment key={row.interview_id}>
                      <tr className="border-y border-ink-900 bg-ink-900 text-white">
                        <td colSpan={5} className="px-3 py-2">
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                            <button
                              type="button"
                              onClick={() => toggleInterview(row.interview_id)}
                              aria-expanded={!collapsed}
                              aria-label={`${collapsed ? "Afficher" : "Masquer"} les réponses de ${label}`}
                              title={collapsed ? "Afficher les réponses" : "Masquer les réponses"}
                              className="-ml-1 inline-flex h-6 w-6 items-center justify-center rounded text-white/80 transition hover:bg-white/15 hover:text-white focus-visible:outline-2 focus-visible:outline-white"
                            >
                              {collapsed ? (
                                <ChevronRight className="h-4 w-4" />
                              ) : (
                                <ChevronDown className="h-4 w-4" />
                              )}
                            </button>
                            <span className="text-sm font-semibold text-white">{label}</span>
                            {row.seed_value && (
                              <span className="text-xs text-white/60">Interview #{row.interview_id}</span>
                            )}
                            <span className="text-xs text-white/60">
                              {row.items.length} réponse{row.items.length > 1 ? "s" : ""}
                            </span>
                            {row.global_status !== "OK" && (
                              <Badge tone={row.global_status === "INCOHERENT" ? "danger" : "warning"}>
                                <AlertTriangle className="h-3 w-3" />
                                {row.global_status === "INCOHERENT" ? "Incohérente" : "À vérifier"}
                              </Badge>
                            )}
                            {row.global_status !== "OK" && (
                              <span className="min-w-0 flex-1 text-xs text-white/80">{row.global_summary}</span>
                            )}
                            {rowIds.length > 1 && (
                              <span className="ml-auto flex gap-1">
                                <Button
                                  size="sm"
                                  variant="inverse"
                                  disabled={busy}
                                  onClick={() =>
                                    void handleBulkDecide(rowIds, "use_ai_proposal", `${label} : réponses validées.`)
                                  }
                                >
                                  Tout valider
                                </Button>
                                <Button
                                  size="sm"
                                  variant="inverse"
                                  disabled={busy}
                                  onClick={() =>
                                    void handleBulkDecide(rowIds, "reject", `${label} : réponses rejetées.`)
                                  }
                                >
                                  Tout rejeter
                                </Button>
                              </span>
                            )}
                          </div>
                        </td>
                      </tr>
                      {!collapsed && row.items.map(({ shortcut, item: it }) => (
                        <ReviewRow
                          key={it.item_id}
                          item={it}
                          shortcut={shortcut}
                          active={activeItemId === it.item_id}
                          selected={selectedIds.has(it.item_id)}
                          editing={editingItemId === it.item_id}
                          busy={busy}
                          rowRef={(el) => {
                            if (el) rowRefs.current.set(it.item_id, el);
                            else rowRefs.current.delete(it.item_id);
                          }}
                          onActivate={() => setActiveItemId(it.item_id)}
                          onToggleSelect={() => toggleSelected(it.item_id)}
                          onStartEdit={() => setEditingItemId(it.item_id)}
                          onCancelEdit={() => setEditingItemId(null)}
                          onDecide={(decision, text) => void handleDecideSingle(it, decision, text)}
                          onRestoreOriginal={() => void handleRestoreOriginal(it)}
                          coding={precodedQuestions[it.question_shortcut]}
                          onRecode={() => setRecodingItem(it)}
                        />
                      ))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {groupedRows.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-2.5 text-xs text-ink-500">
            <span>
              {groupedRows.length} interview(s) · {filteredItemCount} réponse(s)
              <span className="ml-3 hidden lg:inline">
                Raccourcis : <kbd>↑</kbd>/<kbd>↓</kbd> naviguer · <kbd>V</kbd> valider · <kbd>R</kbd>{" "}
                rejeter · <kbd>E</kbd> modifier
              </span>
            </span>
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={page === 0}
                  onClick={() => setCurrentPage((p) => Math.max(0, p - 1))}
                  aria-label="Page précédente"
                  icon={<ChevronLeft className="h-4 w-4" />}
                />
                <span className="px-1 tabular-nums">
                  Page {page + 1} / {totalPages}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={page >= totalPages - 1}
                  onClick={() => setCurrentPage((p) => Math.min(totalPages - 1, p + 1))}
                  aria-label="Page suivante"
                  icon={<ChevronRight className="h-4 w-4" />}
                />
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ */

function BatchSelect({
  batches,
  value,
  onChange,
}: {
  batches: Batch[];
  value: number | null;
  onChange: (batchId: number) => void;
}) {
  return (
    <select
      aria-label="Lot à relire"
      value={value === null ? "" : String(value)}
      onChange={(e) => e.target.value && onChange(Number(e.target.value))}
      className={`${inputClass} w-auto max-w-72`}
    >
      {value === null && <option value="">Choisir un lot…</option>}
      {batches.map((b) => (
        <option key={b.batch_id} value={String(b.batch_id)}>
          Lot #{b.batch_id} — {b.survey_name}
        </option>
      ))}
    </select>
  );
}

function AiNote({ item }: { item: QCItem }) {
  if (item.review_status === "CONFLICT") {
    return <span className="text-red-700">Modifiée dans Askia depuis l&apos;extraction</span>;
  }
  if (item.ai_status === "PENDING") return <span className="text-ink-500">Analyse IA en attente…</span>;
  if (item.ai_status === "AI_ERROR") {
    return <span className="text-amber-700">Erreur IA : {item.ai_reason || "analyse indisponible"}</span>;
  }
  if (item.ai_status === "SEMANTIC_ANOMALY") {
    return <span className="text-red-700">Anomalie : {item.ai_reason || "à vérifier"}</span>;
  }
  if (item.ai_status === "ORTHO_FIX" && item.ai_reason) {
    return <span className="text-ink-500">{item.ai_reason}</span>;
  }
  if (item.ai_status === "CLEAN") return <span className="text-ink-400">Aucune faute détectée</span>;
  return null;
}

const ReviewRow = memo(function ReviewRow({
  item: it,
  shortcut,
  active,
  selected,
  editing,
  busy,
  rowRef,
  onActivate,
  onToggleSelect,
  onStartEdit,
  onCancelEdit,
  onDecide,
  onRestoreOriginal,
  coding,
  onRecode,
}: {
  item: QCItem;
  shortcut: string;
  active: boolean;
  selected: boolean;
  editing: boolean;
  busy: boolean;
  rowRef: (el: HTMLTableRowElement | null) => void;
  onActivate: () => void;
  onToggleSelect: () => void;
  onStartEdit: () => void;
  onCancelEdit: () => void;
  onDecide: (decision: "APPROVED" | "REJECTED", text?: string) => void;
  onRestoreOriginal: () => void;
  coding: PrecodedQuestion | undefined;
  onRecode: () => void;
}) {
  // Every answer of a question with modalities (precoded or "Autre, précisez") gets the button
  const hasCoding = Boolean(coding) || it.precoded_codes != null;
  const canRecode = Boolean(coding?.editable) && it.precoded_code_ids != null;
  const isAutre = coding?.kind === "autre";
  const autreSuggestion =
    isAutre && coding ? suggestModalities(it.raw_text, coding.options)[0] : undefined;
  const alreadyCoded = Boolean(autreSuggestion && it.precoded_code_ids?.includes(autreSuggestion.id));
  const proposal = it.human_final_text ?? it.ai_proposed_text ?? it.raw_text;
  const changed = proposal !== it.raw_text;
  const locked = isLockedForDecision(it);
  const editable = isEditable(it);
  const pushed = it.review_status === "PUSHED";
  const manuallyEdited =
    it.human_final_text !== null && it.human_final_text !== (it.ai_proposed_text ?? it.raw_text);
  const status = REVIEW_STATUS[it.review_status];

  return (
    <tr
      ref={rowRef}
      onClick={onActivate}
      className={`border-b border-line align-top transition-colors ${
        active ? "bg-brand-50/60 shadow-[inset_3px_0_0_var(--color-brand-600)]" : "hover:bg-surface-50"
      }`}
    >
      <td className="px-3 py-3">
        <input
          type="checkbox"
          aria-label={`Sélectionner ${shortcut}`}
          checked={selected}
          disabled={locked}
          onClick={(e) => e.stopPropagation()}
          onChange={onToggleSelect}
          className="h-4 w-4 rounded border-slate-300 accent-brand-600"
        />
      </td>
      <td className="px-3 py-3">
        <div className="font-medium break-words text-ink-900">{shortcut}</div>
        {it.loop_iteration !== null && it.loop_iteration > 1 && (
          <div className="text-xs text-ink-500">Itération {it.loop_iteration}</div>
        )}
      </td>
      <td className="px-3 py-3 break-words text-ink-700">
        {changed ? <DiffViewer before={it.raw_text} after={proposal} mode="before" /> : it.raw_text}
        {hasCoding && (
          <div className="mt-1.5 rounded-md bg-violet-50 px-2 py-1 text-xs text-violet-800">
            <div className="flex items-start justify-between gap-2">
              <span>
                <span className="font-medium">
                  {isAutre
                    ? it.precoded_original_codes != null
                      ? "Codé dans la liste (rectifié) :"
                      : "Codé dans la liste :"
                    : it.precoded_original_codes != null
                      ? "Codé (rectifié) :"
                      : "Codé :"}
                </span>{" "}
                {it.precoded_codes ?? "(codage non lu pour cette réponse)"}
              </span>
              {hasCoding && (
                <button
                  type="button"
                  disabled={busy || !canRecode}
                  onClick={(e) => {
                    e.stopPropagation();
                    onRecode();
                  }}
                  className="shrink-0 font-medium text-violet-700 underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:no-underline"
                  title={
                    !canRecode
                      ? "Liste des modalités indisponible pour ce lot (extrait avant la rectification du codage) : créez un nouveau lot"
                      : coding?.simulated
                        ? "Étude en lecture seule : simulation, Askia n'est pas modifié"
                        : "Choisir d'autres modalités : écrit dans Askia"
                  }
                >
                  Modifier le codage
                  {coding?.simulated && canRecode ? " (simulation)" : ""}
                </button>
              )}
            </div>
            {autreSuggestion && !alreadyCoded && (
              <div className="mt-0.5 text-amber-700">
                Correspond peut-être à la modalité « {autreSuggestion.caption} »
              </div>
            )}
            {it.precoded_original_codes != null && (
              <div className="mt-0.5 text-violet-600/80">Avant : {it.precoded_original_codes}</div>
            )}
          </div>
        )}
      </td>
      <td className="px-3 py-3" onDoubleClick={() => editable && onStartEdit()}>
        {editing ? (
          <InlineEditor
            initialValue={proposal}
            saveLabel={pushed ? "Renvoyer ce texte" : "Valider ce texte"}
            onCancel={onCancelEdit}
            onSave={(v) => onDecide("APPROVED", v)}
          />
        ) : (
          <div className="group flex items-start gap-2">
            <div className="min-w-0 flex-1 space-y-1">
              <div className="break-words whitespace-pre-line text-ink-900">
                {changed ? <DiffViewer before={it.raw_text} after={proposal} mode="after" /> : proposal}
              </div>
              <div className="text-xs">
                {manuallyEdited ? <span className="text-brand-700">Texte modifié manuellement</span> : <AiNote item={it} />}
              </div>
            </div>
            {editable && (
              <button
                type="button"
                title="Modifier le texte (E)"
                aria-label="Modifier le texte"
                onClick={(e) => {
                  e.stopPropagation();
                  onStartEdit();
                }}
                className="rounded p-1 text-ink-400 opacity-0 transition group-hover:opacity-100 hover:bg-surface-100 hover:text-ink-900 focus:opacity-100"
              >
                <Pencil className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        )}
      </td>
      <td className="px-3 py-3">
        <div className="flex flex-col items-end gap-1.5">
          {locked || it.review_status !== "UNREVIEWED" ? (
            <Badge tone={status.tone}>{status.label}</Badge>
          ) : null}
          {pushed && (
            <div className="flex flex-col items-end gap-1">
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                icon={<Pencil className="h-3.5 w-3.5" />}
                onClick={(e) => {
                  e.stopPropagation();
                  onStartEdit();
                }}
                title="Corriger à nouveau puis renvoyer (E)"
              >
                Modifier
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={(e) => {
                  e.stopPropagation();
                  onRestoreOriginal();
                }}
                title="Remettre le texte saisi à l'origine (historique versionné)"
              >
                Restaurer l&apos;original
              </Button>
            </div>
          )}
          {!locked && (
            <div className="flex gap-1">
              <button
                type="button"
                title="Valider la correction (V)"
                disabled={busy}
                onClick={(e) => {
                  e.stopPropagation();
                  onDecide("APPROVED");
                }}
                className={`inline-flex h-8 items-center gap-1 rounded-md border px-2.5 text-xs font-medium transition disabled:opacity-50 ${
                  it.review_status === "APPROVED"
                    ? "border-emerald-600 bg-emerald-600 text-white"
                    : "border-line bg-white text-ink-700 hover:border-emerald-500 hover:text-emerald-700"
                }`}
              >
                <Check className="h-3.5 w-3.5" />
                Valider
              </button>
              <button
                type="button"
                title="Rejeter : garder le texte original (R)"
                aria-label="Rejeter"
                disabled={busy}
                onClick={(e) => {
                  e.stopPropagation();
                  onDecide("REJECTED");
                }}
                className={`inline-flex h-8 w-8 items-center justify-center rounded-md border transition disabled:opacity-50 ${
                  it.review_status === "REJECTED"
                    ? "border-ink-700 bg-ink-700 text-white"
                    : "border-line bg-white text-ink-500 hover:border-red-400 hover:text-red-600"
                }`}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      </td>
    </tr>
  );
});

const InlineEditor = memo(function InlineEditor({
  initialValue,
  saveLabel = "Valider ce texte",
  onCancel,
  onSave,
}: {
  initialValue: string;
  saveLabel?: string;
  onCancel: () => void;
  onSave: (value: string) => void;
}) {
  const [draft, setDraft] = useState(initialValue);
  return (
    <div className="space-y-2" onClick={(e) => e.stopPropagation()}>
      <textarea
        autoFocus
        rows={3}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onCancel();
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) onSave(draft);
        }}
        className="w-full rounded-md border border-brand-500 bg-white px-2.5 py-2 text-sm ring-2 ring-brand-500/20 focus:outline-none"
      />
      <div className="flex items-center justify-end gap-2">
        <span className="mr-auto text-xs text-ink-400">Ctrl+Entrée pour valider · Échap pour annuler</span>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Annuler
        </Button>
        <Button size="sm" variant="primary" onClick={() => onSave(draft)}>
          {saveLabel}
        </Button>
      </div>
    </div>
  );
});
