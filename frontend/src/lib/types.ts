export interface HealthInfo {
  status: string;
  app_mode: "sandbox" | "sqlserver";
  askia_read_only?: boolean;
  askia_writable_survey_ids?: number[];
  llm_provider: string;
  llm_model: string;
}

export interface Account {
  username: string;
  display_name: string;
  role: "admin" | "reviewer";
}

export interface AppUser {
  user_id: number;
  username: string;
  display_name: string;
  role: "admin" | "reviewer";
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface AiInstructions {
  text: string;
  updated_by: string | null;
  updated_at: string | null;
  max_length: number;
}

export interface Survey {
  survey_id: number;
  name: string;
  path: string;
}

export interface OpenQuestion {
  survey_id: number;
  table_name: string;
  column_name: string;
  question_label: string;
  data_type: string;
  max_length: number;
  is_loop: boolean;
  loop_column: string | null;
  shortcut?: string;
  is_hidden?: boolean;
  is_seed?: boolean;
  is_autre_precisez?: boolean;
  is_list_field?: boolean;
  response_count?: number;
  is_precoded?: boolean;
  precoded_with?: string;
  precoded_options?: string[];
  /** "precoded", "autre" (Autre, précisez attached to its closed question) or "" */
  coding_kind?: string;
}

export interface BatchStats {
  total: number;
  pending: number;
  clean: number;
  ortho_fix: number;
  semantic_anomaly: number;
  ai_error?: number;
  skipped: number;
  unreviewed: number;
  approved: number;
  rejected: number;
  pushed: number;
  conflict: number;
  incoherent_interviews?: number;
}

export interface Batch {
  batch_id: number;
  survey_id: number;
  survey_name: string;
  created_by: string;
  assigned_to: string | null;
  created_at: string;
  status: "EXTRACTING" | "ANALYZING_AI" | "READY_FOR_REVIEW" | "COMPLETED";
  stats: BatchStats;
}

export interface QCItem {
  item_id: number;
  batch_id: number;
  survey_id: number;
  target_table: string;
  interview_id: number;
  loop_iteration: number | null;
  question_shortcut: string;
  question_label: string;
  max_length: number;
  raw_text: string;
  ai_status: "PENDING" | "CLEAN" | "ORTHO_FIX" | "SEMANTIC_ANOMALY" | "AI_ERROR" | "SKIPPED";
  ai_proposed_text: string | null;
  ai_reason: string | null;
  ai_confidence: number | null;
  human_final_text: string | null;
  review_status: "UNREVIEWED" | "APPROVED" | "REJECTED" | "PUSHED" | "CONFLICT";
  locked_by: string | null;
  locked_until: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  /** Precoded question: modalities coded by the interviewer in the paired closed question */
  precoded_codes?: string | null;
  precoded_code_ids?: number[] | null;
  /** Coding before the first rectification */
  precoded_original_codes?: string | null;
}

export interface PrecodedQuestion {
  question_shortcut: string;
  max_responses: number;
  /** False when the coding list could not be read: the coding can only be viewed */
  editable: boolean;
  options: { id: number; caption: string }[];
  /** "precoded" (Q12o coded into Q12) or "autre" (Autre, précisez completing a closed list) */
  kind?: "precoded" | "autre";
  /** Read-only study: a change is recorded in the staging database only, Askia is untouched */
  simulated?: boolean;
}

export interface ClaimResult {
  claimed_count: number;
  locked_until: string | null;
  items: QCItem[];
}

export interface RefreshConflictsResult {
  refreshed_count: number;
  unavailable_item_ids: number[];
  message: string;
}

export interface PushResult {
  success: boolean;
  push_group_id: string | null;
  pushed_count: number;
  skipped_noop_count: number;
  truncated_item_ids: number[];
  conflict_item_ids: number[];
  message: string;
  askia_sync_reminder: string | null;
}

export interface VersionHistoryEntry {
  version_id: number;
  push_group_id: string;
  item_id: number;
  survey_id: number;
  target_table: string;
  interview_id: number;
  loop_iteration: number | null;
  question_shortcut: string;
  version_number: number;
  previous_text: string;
  applied_text: string;
  action_type: "PUSH_CORRECTION" | "LOCAL_SIMULATION" | "ROLLBACK";
  applied_by: string;
  applied_at: string;
}

export interface RollbackResult {
  success: boolean;
  rollback_group_id: string | null;
  restored_count: number;
  conflict_item_ids: number[];
  message: string;
  askia_sync_reminder: string | null;
}

export interface MatrixColumn {
  column_key: string;
  shortcut: string;
  question_label: string;
  is_seed: boolean;
}

export interface MatrixInterviewRow {
  interview_id: number;
  seed_value?: string | null;
  cells: Record<string, QCItem[]>;
  global_status: "OK" | "WARNING" | "INCOHERENT";
  global_summary: string;
  global_confidence: number | null;
  has_unreviewed_issues: boolean;
}

export interface BatchMatrix {
  batch_id: number;
  columns: MatrixColumn[];
  rows: MatrixInterviewRow[];
}

export interface BulkDecideResult {
  updated_count: number;
  items: QCItem[];
}

export interface AICommandResult {
  updated_count: number;
  items: QCItem[];
  message: string;
}
