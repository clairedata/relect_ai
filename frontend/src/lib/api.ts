import type {
  PrecodedQuestion,
  Account,
  AiInstructions,
  AppUser,
  AICommandResult,
  Batch,
  BatchMatrix,
  BulkDecideResult,
  ClaimResult,
  HealthInfo,
  OpenQuestion,
  PushResult,
  QCItem,
  RefreshConflictsResult,
  RollbackResult,
  Survey,
  VersionHistoryEntry,
} from "./types";

/** Fired when the session cookie is missing or expired: the app shows the login screen. */
export const UNAUTHORIZED_EVENT = "qc:unauthorized";

/**
 * The identity comes from the HttpOnly session cookie set at login; the `_user` argument is
 * kept only so existing call sites stay unchanged.
 */
async function apiFetch<T>(
  path: string,
  _user: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(path, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (res.status === 401 && !path.startsWith("/api/auth/login")) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }

  if (!res.ok) {
    let detail = `Erreur HTTP ${res.status}`;
    const rawBody = await res.text().catch(() => "");
    if (rawBody) {
      try {
        const errBody = JSON.parse(rawBody);
        if (errBody?.detail) {
          detail = String(errBody.detail);
        }
      } catch {
        if (!rawBody.trimStart().startsWith("<")) {
          detail = `Erreur HTTP ${res.status} : ${rawBody.slice(0, 200)}`;
        } else if (res.status === 500) {
          detail =
            "Erreur HTTP 500 (serveur backend indisponible, non redémarré ou délai dépassé).";
        }
      }
    }
    throw new Error(detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const qcApi = {
  login: (username: string, password: string) =>
    apiFetch<Account>("/api/auth/login", username, {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),

  logout: () => apiFetch<void>("/api/auth/logout", "", { method: "POST" }),

  me: () => apiFetch<Account>("/api/auth/me", ""),

  changePassword: (currentPassword: string, newPassword: string) =>
    apiFetch<void>("/api/auth/change-password", "", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    }),

  listUsers: () => apiFetch<AppUser[]>("/api/users", ""),

  listUserNames: () => apiFetch<string[]>("/api/users/names", ""),

  createUser: (payload: { username: string; password: string; role: string; display_name: string }) =>
    apiFetch<AppUser>("/api/users", "", { method: "POST", body: JSON.stringify(payload) }),

  updateUser: (
    userId: number,
    payload: { display_name?: string; role?: string; is_active?: boolean; new_password?: string }
  ) =>
    apiFetch<AppUser>(`/api/users/${userId}`, "", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  getAiInstructions: () => apiFetch<AiInstructions>("/api/settings/ai-instructions", ""),

  saveAiInstructions: (text: string) =>
    apiFetch<AiInstructions>("/api/settings/ai-instructions", "", {
      method: "PUT",
      body: JSON.stringify({ text }),
    }),

  assignBatch: (batchId: number, assignedTo: string | null) =>
    apiFetch<Batch>(`/api/batches/${batchId}/assign`, "", {
      method: "POST",
      body: JSON.stringify({ assigned_to: assignedTo }),
    }),

  getHealth: (user: string) => apiFetch<HealthInfo>("/api/health", user),

  listSurveys: (user: string) => apiFetch<Survey[]>("/api/surveys", user),

  listOpenQuestions: (user: string, surveyId: number, includeHidden = false) =>
    apiFetch<OpenQuestion[]>(
      `/api/surveys/${surveyId}/questions${includeHidden ? "?include_hidden=true" : ""}`,
      user
    ),

  listBatches: (user: string) => apiFetch<Batch[]>("/api/batches", user),

  getBatch: (user: string, batchId: number) =>
    apiFetch<Batch>(`/api/batches/${batchId}`, user),

  reanalyzeBatch: (
    user: string,
    batchId: number,
    force = true,
    sync = false,
    customPrompt?: string | null
  ) =>
    apiFetch<Batch>(
      `/api/batches/${batchId}/analyze?force=${force ? "true" : "false"}&sync=${sync ? "true" : "false"}`,
      user,
      {
        method: "POST",
        body: JSON.stringify({ custom_prompt: customPrompt?.trim() || null }),
      }
    ),

  createBatch: (
    user: string,
    payload: {
      survey_id: number;
      questions: OpenQuestion[];
      run_ai_sync?: boolean;
      custom_prompt?: string | null;
    }
  ) =>
    apiFetch<Batch>("/api/batches", user, {
      method: "POST",
      body: JSON.stringify({
        survey_id: payload.survey_id,
        questions: payload.questions.map((q) => ({
          table_name: q.table_name,
          column_name: q.column_name,
          question_label: q.question_label,
          max_length: q.max_length,
          is_loop: q.is_loop,
          loop_column: q.loop_column,
        })),
        run_ai_sync: Boolean(payload.run_ai_sync),
        custom_prompt: payload.custom_prompt?.trim() || null,
      }),
    }),

  listBatchItems: (
    user: string,
    batchId: number,
    filters?: { ai_status?: string; review_status?: string; only_mine?: boolean }
  ) => {
    const params = new URLSearchParams();
    if (filters?.ai_status) params.set("ai_status", filters.ai_status);
    if (filters?.review_status) params.set("review_status", filters.review_status);
    if (filters?.only_mine) params.set("only_mine", "true");
    const qs = params.toString();
    return apiFetch<QCItem[]>(
      `/api/batches/${batchId}/items${qs ? `?${qs}` : ""}`,
      user
    );
  },

  getBatchMatrix: (user: string, batchId: number) =>
    apiFetch<BatchMatrix>(`/api/batches/${batchId}/matrix`, user),

  claimItems: (
    user: string,
    batchId: number,
    aiStatus: "ALL_ACTIONABLE" | "SEMANTIC_ANOMALY" | "ORTHO_FIX" = "ALL_ACTIONABLE",
    limit = 50
  ) =>
    apiFetch<ClaimResult>(`/api/batches/${batchId}/claim`, user, {
      method: "POST",
      body: JSON.stringify({ ai_status: aiStatus, limit }),
    }),

  releaseLocks: (user: string, batchId: number) =>
    apiFetch<{ released_count: number }>(`/api/batches/${batchId}/release`, user, {
      method: "POST",
    }),

  listPrecodedQuestions: (user: string, batchId: number) =>
    apiFetch<PrecodedQuestion[]>(`/api/batches/${batchId}/precoded-questions`, user),

  recodeItem: (user: string, itemId: number, codeIds: number[]) =>
    apiFetch<QCItem>(`/api/items/${itemId}/recode`, user, {
      method: "POST",
      body: JSON.stringify({ code_ids: codeIds }),
    }),

  decideItem: (
    user: string,
    itemId: number,
    decision: "APPROVED" | "REJECTED",
    finalText?: string
  ) =>
    apiFetch<QCItem>(`/api/items/${itemId}/decide`, user, {
      method: "POST",
      body: JSON.stringify({
        decision,
        final_text: finalText ?? null,
      }),
    }),

  bulkDecide: (
    user: string,
    batchId: number,
    itemIds: number[],
    mode: "use_ai_proposal" | "custom_text" | "reject",
    customText?: string
  ) =>
    apiFetch<BulkDecideResult>(`/api/batches/${batchId}/bulk-decide`, user, {
      method: "POST",
      body: JSON.stringify({
        item_ids: itemIds,
        mode,
        custom_text: customText ?? null,
      }),
    }),

  runAICommand: (
    user: string,
    batchId: number,
    payload: {
      instruction: string;
      target_scope: "ALL" | "QUESTION" | "INTERVIEW";
      target_column_key?: string | null;
      target_interview_id?: number | null;
    }
  ) =>
    apiFetch<AICommandResult>(`/api/batches/${batchId}/ai-command`, user, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  pushBatch: (user: string, batchId: number, itemIds?: number[]) =>
    apiFetch<PushResult>(`/api/batches/${batchId}/push`, user, {
      method: "POST",
      body: JSON.stringify({ item_ids: itemIds ?? null }),
    }),

  refreshConflicts: (user: string, batchId: number, itemIds?: number[]) =>
    apiFetch<RefreshConflictsResult>(`/api/batches/${batchId}/refresh-conflicts`, user, {
      method: "POST",
      body: JSON.stringify({ item_ids: itemIds ?? null }),
    }),

  listHistory: (
    user: string,
    filters?: { survey_id?: number; interview_id?: number; push_group_id?: string }
  ) => {
    const params = new URLSearchParams();
    if (filters?.survey_id) params.set("survey_id", String(filters.survey_id));
    if (filters?.interview_id) params.set("interview_id", String(filters.interview_id));
    if (filters?.push_group_id) params.set("push_group_id", filters.push_group_id);
    const qs = params.toString();
    return apiFetch<VersionHistoryEntry[]>(`/api/history${qs ? `?${qs}` : ""}`, user);
  },

  rollbackCell: (user: string, itemId: number, targetVersion?: number) =>
    apiFetch<RollbackResult>("/api/rollback/cell", user, {
      method: "POST",
      body: JSON.stringify({
        item_id: itemId,
        target_version: targetVersion ?? null,
      }),
    }),

  rollbackInterview: (
    user: string,
    surveyId: number,
    interviewId: number,
    targetMode: "previous" | "original"
  ) =>
    apiFetch<RollbackResult>("/api/rollback/interview", user, {
      method: "POST",
      body: JSON.stringify({
        survey_id: surveyId,
        interview_id: interviewId,
        target_mode: targetMode,
      }),
    }),

  rollbackPushGroup: (user: string, pushGroupId: string) =>
    apiFetch<RollbackResult>("/api/rollback/push-group", user, {
      method: "POST",
      body: JSON.stringify({ push_group_id: pushGroupId }),
    }),
};
