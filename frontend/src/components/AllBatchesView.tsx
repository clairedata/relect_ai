"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowRight, FolderKanban, Plus, RefreshCw, Search } from "lucide-react";
import { qcApi } from "@/lib/api";
import type { Account, Batch } from "@/lib/types";
import {
  Badge,
  Banner,
  BatchStatusBadge,
  Button,
  Card,
  EmptyState,
  PageHeader,
  ProgressBar,
  formatDate,
  inputClass,
} from "@/components/ui";

interface AllBatchesViewProps {
  batches: Batch[];
  activeBatchId: number | null;
  onOpenReview: (batchId: number) => void;
  onRefreshBatches: () => Promise<void>;
  onNewExtraction: () => void;
  account: Account;
  onBatchUpdated: (batch: Batch) => void;
}

export function AllBatchesView({
  batches,
  activeBatchId,
  onOpenReview,
  onRefreshBatches,
  onNewExtraction,
  account,
  onBatchUpdated,
}: AllBatchesViewProps) {
  const [query, setQuery] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [userNames, setUserNames] = useState<string[]>([]);
  const isAdmin = account.role === "admin";

  useEffect(() => {
    if (isAdmin) qcApi.listUserNames().then(setUserNames).catch(() => setUserNames([]));
  }, [isAdmin]);

  const assign = async (batchId: number, assignee: string | null) => {
    setError(null);
    try {
      onBatchUpdated(await qcApi.assignBatch(batchId, assignee));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action impossible");
      void onRefreshBatches();
    }
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return batches;
    return batches.filter(
      (b) =>
        b.survey_name.toLowerCase().includes(q) ||
        String(b.batch_id).includes(q) ||
        String(b.survey_id).includes(q) ||
        b.created_by.toLowerCase().includes(q) ||
        (b.assigned_to ?? "libre").toLowerCase().includes(q)
    );
  }, [batches, query]);

  const refresh = async () => {
    setRefreshing(true);
    try {
      await onRefreshBatches();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Lots"
        description={
          isAdmin
            ? "Tous les lots, quel que soit le relecteur."
            : "Vos lots et les lots libres. Un lot pris par un autre relecteur n'apparaît pas ici."
        }
        actions={
          <>
            <Button
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              loading={refreshing}
              onClick={() => void refresh()}
            >
              Actualiser
            </Button>
            <Button
              size="sm"
              variant="primary"
              icon={<Plus className="h-3.5 w-3.5" />}
              onClick={onNewExtraction}
            >
              Nouvelle extraction
            </Button>
          </>
        }
      />

      {error && (
        <div className="mb-4">
          <Banner tone="error" onClose={() => setError(null)}>
            {error}
          </Banner>
        </div>
      )}

      <Card>
        <div className="border-b border-line p-3">
          <div className="relative max-w-sm">
            <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-ink-400" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Rechercher une étude, un lot, un relecteur…"
              className={`${inputClass} pl-9`}
            />
          </div>
        </div>

        {batches.length === 0 ? (
          <EmptyState
            icon={<FolderKanban className="h-5 w-5" />}
            title="Aucun lot pour le moment"
            description="Lancez une extraction pour analyser les réponses ouvertes d'une étude."
            action={
              <Button variant="primary" size="sm" onClick={onNewExtraction}>
                Nouvelle extraction
              </Button>
            }
          />
        ) : filtered.length === 0 ? (
          <EmptyState title="Aucun lot ne correspond à cette recherche" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-left text-sm">
              <thead>
                <tr className="border-b border-line bg-surface-50 text-xs font-medium text-ink-500">
                  <th className="px-4 py-2.5 font-medium">Lot</th>
                  <th className="px-4 py-2.5 font-medium">Statut</th>
                  <th className="px-4 py-2.5 font-medium">Relecteur</th>
                  <th className="px-4 py-2.5 text-right font-medium">Réponses</th>
                  <th className="px-4 py-2.5 text-right font-medium">À corriger</th>
                  <th className="px-4 py-2.5 text-right font-medium">Validées</th>
                  <th className="w-44 px-4 py-2.5 font-medium">Avancement</th>
                  <th className="px-4 py-2.5 font-medium">Créé</th>
                  <th className="px-4 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {filtered.map((b) => {
                  const toFix =
                    b.stats.ortho_fix + b.stats.semantic_anomaly + (b.stats.ai_error ?? 0);
                  const decided = b.stats.approved + b.stats.pushed + b.stats.rejected;
                  return (
                    <tr
                      key={b.batch_id}
                      className={b.batch_id === activeBatchId ? "bg-brand-50/40" : "hover:bg-surface-50"}
                    >
                      <td className="px-4 py-3">
                        <div className="font-medium text-ink-900">{b.survey_name}</div>
                        <div className="text-xs text-ink-500">
                          Lot #{b.batch_id} · Étude #{b.survey_id}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <BatchStatusBadge status={b.status} />
                      </td>
                      <td className="px-4 py-3">
                        {isAdmin ? (
                          <select
                            aria-label={`Relecteur du lot ${b.batch_id}`}
                            value={b.assigned_to ?? ""}
                            onChange={(e) => void assign(b.batch_id, e.target.value || null)}
                            className={`${inputClass} h-8 w-auto max-w-40 text-xs`}
                          >
                            <option value="">Libre</option>
                            {Array.from(new Set([...userNames, ...(b.assigned_to ? [b.assigned_to] : [])])).map(
                              (u) => (
                                <option key={u} value={u}>
                                  {u === account.username ? `${u} (vous)` : u}
                                </option>
                              )
                            )}
                          </select>
                        ) : b.assigned_to === account.username ? (
                          <div className="flex items-center gap-1.5">
                            <Badge tone="brand">Vous</Badge>
                            <Button size="sm" variant="ghost" onClick={() => void assign(b.batch_id, null)}>
                              Libérer
                            </Button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-1.5">
                            <Badge>Libre</Badge>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => void assign(b.batch_id, account.username)}
                            >
                              Prendre
                            </Button>
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">{b.stats.total}</td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        <span className={toFix > 0 ? "font-medium text-amber-700" : "text-ink-500"}>
                          {toFix}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        {b.stats.approved + b.stats.pushed}
                      </td>
                      <td className="px-4 py-3">
                        <ProgressBar value={Math.min(decided, toFix)} max={toFix} />
                      </td>
                      <td className="px-4 py-3 text-xs text-ink-500">
                        <div>{formatDate(b.created_at)}</div>
                        <div>{b.created_by}</div>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => onOpenReview(b.batch_id)}
                          icon={<ArrowRight className="h-3.5 w-3.5" />}
                        >
                          Ouvrir
                        </Button>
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
  );
}
