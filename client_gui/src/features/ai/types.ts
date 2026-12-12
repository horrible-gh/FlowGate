export type { AiRole, AiRoleValue, AiRoleOption, AiAccountRole, MyAiRoles, AiRoleValues, CardAiRole, CardAiRoles } from './roles/types'

// AI Settings types (v0.2 the earlier change the earlier implementation, product semantics the earlier change the earlier implementation)

export type ProviderExecType = 'cli' | 'api'
// Where the AI runs: FlowGate itself (local) or a receiving Agent on another machine (remote).
export type ExecLocation = 'local' | 'remote'

// system = managed by an administrator, user = one user's own AI (runs on that user's Agent).
export type AiOwnerScope = 'system' | 'user'

// One AI connection (internally still a "provider"; user-facing wording is "AI connection").
export interface ProviderItem {
  id: string
  name: string
  exec_type: ProviderExecType
  kind: string
  enabled: boolean
  cli_command?: string | null
  api_base_url?: string | null
  api_model?: string | null
  api_key?: string | null
  api_key_set?: boolean
  api_key_hint?: string | null
  owner_scope?: AiOwnerScope
  exec_location?: ExecLocation
  // Remote CLI only: the Agent that runs it (the server requires it for remote CLI).
  target_agent_id?: string | null
}

// ── CLI model catalog and composition (GET /ai-settings/cli-model-catalog,
// POST /ai-settings/cli-preset-compose, POST /ai-settings/cli-preset-parse) ──────
export interface CliModelCatalogEntry {
  versions: string[]
  models: string[]
  efforts: string[]
  defaults: { version: string; model: string; effort: string; executable: string }
}

export type CliModelCatalog = Record<string, CliModelCatalogEntry>

export interface CliModelSelection {
  kind: string
  version: string
  model: string
  effort: string
  executable: string
}

export interface CliPresetComposeInput {
  kind: string
  version?: string
  model?: string
  effort?: string
  executable?: string
  timeout_seconds?: number
}

export interface CliPresetComposeResult {
  cli_command: string
  name: string
  selection: CliModelSelection
}

// kind is "custom" with selection null when the command is not exactly a composed one.
export interface CliPresetParseResult {
  kind: string
  selection: CliModelSelection | null
}

// ── Owned AI lists (system settings > "시스템 AI", personal settings > "내 AI") ──────

export interface SystemAiSettings {
  providers: ProviderItem[]
  default_provider_id: string | null
  execution_policy?: AiExecutionPolicy
  updated_at: string | null
}

// System AI as every signed-in user sees it (read-only; no command, URL or key hint).
export interface VisibleSystemAi {
  providers: ProviderItem[]
  default_provider_id: string | null
  execution_policy?: undefined
}

// my display order over system AI and my AI (GET/PUT /me/ai-order). For an administrator the
// system AI's relative order is the fallback order (linked): a save that changes it reports system_order_changed.
export interface UserAiOrder {
  order: string[]
  customized?: boolean
  linked_to_fallback?: boolean
  system_order_changed?: boolean
}

export interface UserAiSettings {
  providers: ProviderItem[]
  // My default AI (a system AI or my own); null = follow the system default.
  default_provider_id?: string | null
  system_default_provider_id?: string | null
  updated_at: string | null
}

// Launch probe of a system AI's command on the server (not stored).
export interface AiProbeResult {
  // api_failed (F130): a saved API connection answered with an error; reason = connection-test cause.
  status: 'ok' | 'launched' | 'command_failed' | 'api_failed' | 'skipped' | string
  reason?: string | null
  message?: string | null
  exit_code?: number | null
  stderr_tail?: string
}

// ── Connection test (isolated baseline probe; not a capability evaluation) ───────

export type ConnectionTestLifecycle = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
export type ConnectionTestResult = 'responded' | 'no_response' | null

export interface AiConnectionTest {
  test_id: string
  project_id: string
  provider_id: string
  provider_name?: string | null
  lifecycle: ConnectionTestLifecycle
  result: ConnectionTestResult
  reason_code?: string | null
  diagnostic_summary?: string | null
  is_stale: boolean
  created_at: string
  started_at?: string | null
  finished_at?: string | null
}

export interface AiConnectionTestCurrent {
  provider_id: string
  current: AiConnectionTest | null
  latest_history: AiConnectionTest | null
}

// ── AI Evaluation (judge-scored Scratch task) ──────────────────────────────────

export type EvaluationLifecycle =
  | 'pending'
  | 'preparing'
  | 'running'
  | 'reviewing'
  | 'completed'
  | 'failed'
  | 'cancelled'

export const ACTIVE_EVALUATION_LIFECYCLES: EvaluationLifecycle[] = ['pending', 'preparing', 'running', 'reviewing']

export const EVALUATION_CRITERIA = [
  'instruction_understanding',
  'task_decomposition',
  'reasoning',
  'execution',
  'verification',
  'reporting',
] as const
export type EvaluationCriterion = (typeof EVALUATION_CRITERIA)[number]

export interface AiEvaluationParty {
  provider_id: string
  provider_name: string | null
}

export interface AiEvaluationScore {
  key: EvaluationCriterion | string
  description: string | null
  score: number | null
  rationale: string | null
}

export interface AiEvaluationArtifact {
  path: string
  size: number
  sha256: string | null
  origin: 'created' | 'modified' | 'unchanged'
  excerpt: string | null
}

// Optional human review of a completed evaluation. Its score, when given, is the final score.
export interface AiHumanReview {
  score: number | null
  comment: string | null
  reviewer_id: string | null
  reviewed_at: string
}

// Checks the FlowGate server runs after the target finishes (set `checks`, detail `task.checks`).
export interface AiEvaluationChecks {
  files: AiEvaluationSampleFile[]
  command: string
}

export type TargetLimitMin = 30 | 60 | 120

export type EvaluationCheckStatus = 'passed' | 'failed' | 'timed_out' | 'error'

// null/absent: the task has no checks, or the evaluation never reached the check step.
export interface AiEvaluationCheckRun {
  status: EvaluationCheckStatus
  exit_code: number | null
  passed: number | null
  total: number | null
  duration_ms: number | null
  command: string
  output_tail: string
  reason_code: string | null
}

// Filled only when the task step ended on its time limit.
export interface AiEvaluationTargetTiming {
  limit_sec: number
  elapsed_sec: number
  agent_received_at: string | null
  agent_started_at: string | null
}

export type EvaluationRoundCommandStatus = 'passed' | 'failed' | 'timed_out' | 'error' | 'refused'

export interface AiEvaluationRoundCommand {
  command: string
  status: EvaluationRoundCommandStatus
  exit_code: number | null
  output_tail: string
}

export interface AiEvaluationRound {
  round: number
  elapsed_sec: number
  commands: AiEvaluationRoundCommand[]
}

// done: the target ended it / time: the time limit ran out / rounds: the round cap was reached.
export type EvaluationEndedBy = 'done' | 'time' | 'rounds'

// null/absent: no round loop ran (server-CLI target, older evaluations). The list has no `rounds`.
// ended_by is null while the rounds still run, and after a cancel or a failure.
export interface AiEvaluationTargetRounds {
  count: number
  ended_by: EvaluationEndedBy | null
  rounds?: AiEvaluationRound[]
}

export interface AiEvaluation {
  evaluation_id: string
  target: AiEvaluationParty
  judge: AiEvaluationParty
  lifecycle: EvaluationLifecycle
  task: {
    title: string | null
    summary: string | null
    instruction?: string | null
    checks?: AiEvaluationChecks | null
  }
  // total_score = judge AI, final_score = human score if reviewed, else total_score.
  total_score: number | null
  final_score: number | null
  human_review: AiHumanReview | null
  evaluation_set: { set_id: string; name: string | null; revision: number | null } | null
  // Evaluation ran on an older revision of its task.
  stale?: boolean
  review_summary: string | null
  scores: AiEvaluationScore[]
  failure_stage?: string | null
  reason_code?: string | null
  can_cancel?: boolean
  target_limit_sec?: number
  check_run?: AiEvaluationCheckRun | null
  target_timing?: AiEvaluationTargetTiming | null
  target_rounds?: AiEvaluationTargetRounds | null
  diagnostic_summary?: string | null
  scratch_ref?: string | null
  target_report?: string | null
  artifacts?: AiEvaluationArtifact[]
  artifact_count?: number
  created_at: string
  started_at?: string | null
  finished_at?: string | null
}

// Scores are stored 0-100 and shown on the 10-point scale of 09-ai-settings.html (86 -> "8.6").
export function formatScore(score: number | null | undefined): string {
  return typeof score === 'number' ? (score / 10).toFixed(1) : '—'
}

export function scoreClass(score: number): string {
  if (score >= 80) return 'score-high'
  if (score >= 60) return 'score-mid'
  return 'score-low'
}

export interface AiEvaluationHistoryResponse {
  items: AiEvaluation[]
  next_cursor: string | null
}

export interface AiEvaluationSampleFile {
  path: string
  content: string
}

// Reusable task: fixes instruction/constraints so several AIs run the same task.
// sample_files/criteria null = not fixed yet; fixed = both are set.
export interface AiEvaluationSet {
  set_id: string
  name: string
  instruction: string
  constraints: string[]
  sample_files: AiEvaluationSampleFile[] | null
  criteria: Record<string, string> | null
  checks?: AiEvaluationChecks | null
  revision: number
  fixed: boolean
  created_at?: string
  updated_at?: string
}

export interface AiEvaluationSetInput {
  name: string
  instruction: string
  constraints: string[]
  sample_files?: AiEvaluationSampleFile[] | null
  criteria?: Record<string, string> | null
  // Not sent by the screen: the server keeps the stored checks when it is left out.
  checks?: AiEvaluationChecks | null
  reset_package?: boolean
}

// kind=set: every evaluation of the task; kind=adhoc: one evaluation without a task.
export interface AiEvaluationGroup {
  kind: 'set' | 'adhoc'
  set: AiEvaluationSet | null
  title: string | null
  latest_at: string
  evaluations: AiEvaluation[]
}

export interface AiEvaluationGroupsResponse {
  items: AiEvaluationGroup[]
  next_cursor: string | null
}

export interface AiEvaluationBatchResult {
  started: AiEvaluation[]
  failed: { target_provider_id: string; code: string }[]
}

// ── AI Group (team: members + custom roles + mapping, optional Supervisor) ──────

export type AiConnectionStatus = 'available' | 'unavailable' | 'broken'

export interface AiConnectionRef {
  provider_id: string
  provider_name: string | null
  is_available: boolean
  status: AiConnectionStatus
}

// Latest completed evaluation of a member's AI connection (null = not evaluated yet).
export interface AiLatestEvaluation {
  evaluation_id: string
  total_score: number | null
  finished_at: string | null
}

export interface AiGroupMember extends AiConnectionRef {
  member_id: string
  role_ids: string[]
  latest_evaluation?: AiLatestEvaluation | null
  // Latest evaluation scores on the criteria of the member's roles (0-100, null = no data).
  fit_score?: number | null
  created_at?: string
}

export interface AiGroupRole {
  role_id: string
  name: string
  description: string | null
  // Criteria the role relies on for member fit. Empty = all criteria.
  criteria: string[]
  position: number
  member_ids: string[]
}

export type AiGroupType = 'general' | 'role'

export interface AiGroup {
  ai_group_id: string
  group_type?: AiGroupType
  // F90-49: system = an administrator's (shared) group everyone sees, user = the viewer's own group. Missing = system.
  owner_scope?: AiOwnerScope
  // Whether the viewer may change this group (system: system.settings.manage, user: the owner).
  can_edit?: boolean
  name: string
  description: string | null
  enabled: boolean
  is_default: boolean
  members: AiGroupMember[]
  roles: AiGroupRole[]
  supervisor: (AiConnectionRef & { member_id: string; latest_evaluation?: AiLatestEvaluation | null }) | null
  member_count: number
  role_count: number
  status: 'ok' | 'empty' | 'attention'
  created_at?: string
  updated_at?: string
}

export interface AiGroupInput {
  group_type?: AiGroupType
  name: string
  description?: string | null
}

// Creation only: the owner cannot change afterwards (PUT refuses owner_scope).
export interface AiGroupCreateInput extends AiGroupInput {
  owner_scope?: AiOwnerScope
}

export interface AiGroupUpdateInput extends AiGroupInput {
  supervisor_member_id?: string | null
}

export interface AiGroupRoleInput {
  name: string
  description?: string | null
  criteria?: string[]
}

export interface AiGroupStateInput {
  enabled?: boolean
  is_default?: boolean
}

// Repeat-count choices: the requester's own ceiling (default: system setting ai_repeat_count_max).
export interface AiExecutionPolicy {
  repeat_count_max: number
  repeat_count_min: number
  repeat_count_hard_max: number
}

// v02test.0089 my AI preferences (GET/PATCH /me/ai-preferences).
// title_provider: 'auto' (no pick of my own: the system rule), 'off', 'executor' (the AI that answered) or a provider id.
// repeat_count_max: my own value (null = not set, 1~30); the effective value is mine, else repeat_count_default.
export interface MyAiPreferences {
  title_provider: string
  title_provider_effective: string
  repeat_count_max: number | null
  repeat_count_max_effective: number
  repeat_count_default: number
  repeat_count_min: number
  repeat_count_hard_max: number
}

export interface MyAiPreferencesUpdate {
  title_provider?: string
  repeat_count_max?: number | null
}

// Group profiles are separate from account/card AiRoleValue semantics.
export type RoleProfileRole = 'instruction' | 'execution' | 'review'
export type RoleProfileValue =
  | { kind: 'unset' | 'inherit' | 'not_used' }
  | { kind: 'assigned'; provider_id: string; provider_name?: string | null; is_available?: boolean; status?: AiConnectionStatus }
export interface AiRoleProfile {
  type_key: string
  position: number
  roles: Record<RoleProfileRole, RoleProfileValue>
}
// Review count of one row: `review_count` is the stored value (null = inherit the common row, or the default 0 on the
// common row; it may lie outside the current choices), `effective_review_count` is what a new card copies.
export interface RoleProfileReviewCount {
  review_count: number | null
  effective_review_count: number
  source: 'type' | 'common' | 'default'
}
export interface AiRoleProfiles {
  ai_group_id: string
  owner_scope?: AiOwnerScope
  can_edit?: boolean
  items: AiRoleProfile[]
  // Keyed like `items[].type_key`, a row each.
  review_counts: Record<string, RoleProfileReviewCount>
}
export interface AiRoleProfileOptions {
  types: { type_key: string; label: string }[]
  providers: { provider_id: string; provider_name: string }[]
  // The server's review-count choices (0 = none, 1..max); -1 is not offered.
  review_count_choices: number[]
  review_count_default: number
}
