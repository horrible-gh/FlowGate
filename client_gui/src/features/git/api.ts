// Git action adapter of the Designer Git part. Every endpoint here is an
// existing server contract the v0.1 GitStatusPanel / GitMergeReviewDialog already use
//this file only adds the request shapes and the snake_case-to-model
// boundary. The status / AI activity / file diff reads live in features/project.
//
//   conflicts   GET   /api/v1/groups/{gid}/git/merge/{merge_id}/conflicts
//   abort       POST  /api/v1/groups/{gid}/git/merge/{merge_id}/abort
//   review      GET   /api/v1/groups/{gid}/git/merge/{merge_id}/review
//   approve     POST  /api/v1/groups/{gid}/git/merge/{merge_id}/approve   { attempt_id, review_fingerprint }
//   reject      POST  /api/v1/groups/{gid}/git/merge/{merge_id}/reject    { reason, provider_id, provider_pinned }
//   finalize    POST  /api/v1/groups/{gid}/git/finalize                   { action, git_target_branch? }
//   push        POST  /api/v1/projects/{pid}/git/push                     { branch }
//   base ops    POST  /api/v1/projects/{pid}/git/base-commit | base-revert | base-remove
//   resolve     POST  /api/v1/groups/{gid}/git/merge/{merge_id}/resolve   { files: [{ path, chunks }], complete: true }
//   AI          POST  /api/v1/ai-invoke/start (resolve_conflict) · POST /api/v1/ai-invoke/{run}/cancel
//   providers   GET   /api/v1/ai-invoke/providers?project=
//
// the project Git settings contracts the v0.1 GitSettingsView uses, for the
// Git tab's own `Git Connection` window (no new endpoint, no new field):
//
//   config      GET   /api/v1/projects/{pid}/git/config
//   save        PUT   /api/v1/projects/{pid}/git/config            { repo_url, provider, username, secret, base_branch, enabled: true }
//   test        POST  /api/v1/projects/{pid}/git/test-connection   { repo_url, username, secret, base_branch, provider }
//   provision   GET | POST /api/v1/projects/{pid}/git/provision
//
// the Group worktree contracts of the Git tab's worktree
// area, in their own section at the end ("Group worktree"); none of the functions above changes.
//
// Errors are thrown as GitRequestError carrying `normalizeGitError`'s code / status — the
// server `message` is never surfaced.
import { deleteRequest, getRequest, postRequest, putRequest } from '@shared/api'
import { normalizeGitError } from '@shared/gitErrors'
import type { GitExecution, GitExecutionRequest } from './gitExecution'
import { toStationCatalog, toStationHistory, toStationMerge, type StationCatalog, type StationFetch, type StationHistory, type StationMerge } from './stationWire'
import {
  abortFailureOf,
  API,
  call,
  flag,
  GitRequestError,
  groupGit,
  idOrNull,
  int,
  isRecord,
  mergePath,
  num,
  pathOrNull,
  projectGit,
  records,
  resolverAttemptOf,
  str,
  strList,
  strOrNull,
  toConfigView,
  toProvisionView,
  toSlashes,
  type Envelope,
  type RawConfigAnswer,
  type RawConflicts,
  type RawProvisionView,
} from './apiWire'
import {
  executionOf,
  resultOf,
  selectionBody,
  statusAfter,
  toManualMergeView,
  toMergeResultsView,
  toRefsFetchGroup,
  toWorktreeStatus,
  type ResultEnvelope,
} from './worktreeWire'
import type {
  GitApproveResult,
  GitBaseCommitResult,
  GitBaseFileResult,
  GitBaseRemoveResult,
  GitBaseRevertResult,
  GitConfigSave,
  GitConfigView,
  GitAbortFailureSession,
  GitConflictSession,
  GitConnectionTest,
  GitForceCleanupPreview,
  GitForceCleanupResult,
  GitFinalizeAction,
  GitFinalizeResult,
  GitProviders,
  GitProvisionResult,
  GitProvisionView,
  GitRejectResult,
  GitResolveResult,
  GitReview,
  GitChunkResolution,
  ManualMergeResult,
  ManualMergeView,
  MergeResultPushResult,
  MergeRollbackResult,
  MergeRollbackView,
  MergeResultsView,
  RefsFetchResult,
  WorktreeCommitResult,
  WorktreeCommitSuggestion,
  WorktreeFileResult,
  WorktreeFilesResult,
  WorktreeSelection,
  WorktreeStageResult,
  WorktreeStatus,
} from './types'

export { abortFailureOf, gitErrorOf, gitReasonOf, GitRequestError, resolverAttemptOf } from './apiWire'
export { worktreeErrorDetails, worktreeErrorOf } from './worktreeWire'

export async function fetchStationBranches(projectId: string): Promise<StationCatalog> {
  return toStationCatalog(await call<Envelope & Record<string, unknown>>(() => getRequest(`${projectGit(projectId)}/branches`)))
}
export async function createStationBranch(projectId: string, name: string, sourceBranch: string): Promise<void> {
  await call(() => postRequest<Envelope>(`/api/v1/projects/${encodeURIComponent(projectId)}/git/branches`, { name, source_branch: sourceBranch }))
}
export async function importStationBranch(projectId: string, name: string): Promise<void> {
  await call(() => postRequest<Envelope>(`/api/v1/projects/${encodeURIComponent(projectId)}/git/branches/import`, { name }))
}
/** Deletes the local branch; origin keeps its own. The name keeps its slashes, as the route takes it. */
export async function deleteStationBranch(projectId: string, name: string): Promise<void> {
  await call(() => deleteRequest<Envelope>(`${projectGit(projectId)}/branches/${name.split('/').map(encodeURIComponent).join('/')}`))
}
/** The merge that stopped on a conflict, or null when it is done. `push` always goes out: the server pushes when it is left out. */
export async function mergeStationBranches(projectId: string, source: string, target: string, push: boolean): Promise<StationMerge | null> {
  const data = await call<Envelope & Record<string, unknown>>(() =>
    postRequest(`${projectGit(projectId)}/branches/merge`, { source_branch: source, target_branch: target, push }))
  return data.status === 'merged' ? null : toStationMerge(data)[0] ?? null
}
export async function abortStationMerge(projectId: string, mergeId: number): Promise<void> {
  await call(() => postRequest<Envelope>(`${projectGit(projectId)}/merge/${mergeId}/abort`, {}))
}
/** Reads origin and moves the base up to it when nothing stands in the way. */
export async function fetchStationBase(projectId: string): Promise<StationFetch> {
  const { result } = await call<Envelope & { result?: Record<string, unknown> }>(() => postRequest(`${projectGit(projectId)}/fetch`, {}))
  return { advanced: flag(result?.advanced), ahead: int(result?.ahead_count), behind: int(result?.behind_count) }
}
/** One page of the commit history on a base, null for the first one; `cursor` is the `nextCursor` of the page before it. */
export async function fetchStationHistory(projectId: string, base: string | null, cursor: string | null): Promise<StationHistory> {
  const data = await call<Envelope & Record<string, unknown>>(() => getRequest(`${projectGit(projectId)}/history`, { limit: 500, ...(base ? { base } : {}), ...(cursor ? { cursor } : {}) }))
  return toStationHistory(data)
}

// ── Conflict session ───────────────────────────────────────────────────────────────────

// Session kinds of a TR rewind's revert / a forward restore's reapply (db/git_integration.py).
const TR_SESSION_KINDS: readonly string[] = ['tr_revert', 'tr_reapply']

export async function fetchConflicts(groupId: string, mergeId: number): Promise<GitConflictSession> {
  const data = await call(() => getRequest<RawConflicts>(`${mergePath(groupId, mergeId)}/conflicts`))
  const resolved = new Set(strList(data.resolved_paths))
  return {
    mergeId: typeof data.merge_id === 'number' ? data.merge_id : mergeId,
    branch: str(data.branch),
    baseBranch: str(data.base_branch),
    targetBranch: str(data.target_branch),
    trConflict: (!!data.tr_conflict && typeof data.tr_conflict === 'object') || TR_SESSION_KINDS.includes(str(data.kind) ?? ''),
    // a Graph card result's merge (kind graph_attempt_merge) is handled in the card, not here.
    graphMerge: str(data.kind) === 'graph_attempt_merge',
    // the file content is kept — the direct resolver shows its chunks.
    files: (data.files ?? [])
      .filter((f) => f && typeof f.path === 'string' && f.path)
      .map((f) => ({
        path: toSlashes(f.path as string),
        conflictCount: typeof f.conflict_count === 'number' ? f.conflict_count : 0,
        content: typeof f.content === 'string' ? f.content : '',
        resolved: resolved.has(toSlashes(f.path as string)),
      })),
    abortFailure: abortFailureOf(data.abort_failure),
    resolverAttempt: resolverAttemptOf(data.resolver_attempt),
    companionFiles: (data.companion_files ?? [])
      .filter((c) => c && typeof c.path === 'string' && c.path)
      .map((c) => ({ path: toSlashes(c.path as string), sourcePath: typeof c.source_path === 'string' && c.source_path ? toSlashes(c.source_path) : null })),
  }
}

export async function abortMerge(groupId: string, mergeId: number): Promise<void> {
  await call(() => postRequest<Envelope>(`${mergePath(groupId, mergeId)}/abort`, {}))
}

// ── Administrator force cleanup (API, used by 0008) ──────────────────

interface RawForceCleanup extends Envelope {
  result?: Record<string, unknown> | null
}

/** GET …/merge/{id}/force-cleanup — read only: what the cleanup would reset. 403 for anyone but an administrator. */
export async function fetchForceCleanupPreview(groupId: string, mergeId: number): Promise<GitForceCleanupPreview> {
  const data = await call(() => getRequest<RawForceCleanup>(`${mergePath(groupId, mergeId)}/force-cleanup`))
  const r = data.result ?? {}
  return {
    mergeId: num(r.merge_id) ?? mergeId,
    workspace: strOrNull(r.workspace),
    targetBranch: strOrNull(r.target_branch),
    head: strOrNull(r.head),
    baselineHead: strOrNull(r.baseline_head),
    headMatchesBaseline: typeof r.head_matches_baseline === 'boolean' ? r.head_matches_baseline : null,
    discardedPaths: strList(r.discarded_paths),
    abortFailure: abortFailureOf(r.abort_failure),
    groupBranchUntouched: r.group_branch_untouched !== false,
  }
}

/** POST …/merge/{id}/force-cleanup — the administrator's last resort; the server closes the session like an abort. */
export async function forceCleanup(groupId: string, mergeId: number): Promise<GitForceCleanupResult> {
  const data = await call(() => postRequest<RawForceCleanup>(`${mergePath(groupId, mergeId)}/force-cleanup`, {}))
  const r = data.result ?? {}
  return {
    status: strOrNull(r.status) ?? '',
    forced: r.forced === true,
    workspace: strOrNull(r.workspace),
    targetBranch: strOrNull(r.target_branch),
    resetHead: strOrNull(r.reset_head),
    discardedPaths: strList(r.discarded_paths),
    branchPreserved: r.branch_preserved !== false,
  }
}

/** GET /projects/{pid}/git/merge-abort-failures — administrators only: the open sessions marked "Cleanup failed". */
export async function fetchAbortFailures(projectId: string): Promise<GitAbortFailureSession[]> {
  const data = await call(() => getRequest<RawForceCleanup>(`${projectGit(projectId)}/merge-abort-failures`))
  const sessions = (data.result as { sessions?: unknown } | null | undefined)?.sessions
  if (!Array.isArray(sessions)) return []
  return sessions.flatMap((item): GitAbortFailureSession[] => {
    const row = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>
    const mergeId = num(row.merge_id)
    if (mergeId === null) return []
    return [{
      mergeId,
      groupId: strOrNull(row.group_id),
      kind: strOrNull(row.kind),
      targetBranch: strOrNull(row.target_branch),
      abortFailure: abortFailureOf(row.abort_failure),
      touchedAt: strOrNull(row.touched_at),
    }]
  })
}

/** Splits a group id into the project / module / group triple ai-invoke wants. */
export function splitGroupId(groupId: string): { project: string; module: string; group: string } | null {
  const parts = groupId.split('.')
  if (parts.length < 3 || parts.some((p) => p === '')) return null
  return { project: parts[0], module: parts[1], group: parts.slice(2).join('.') }
}

/**
 * POST …/merge/{id}/resolve for one file, chunk by chunk (direct resolve).
 * `complete` is always sent: the server only closes the conflict (resolved_pending_review) once no
 * file has markers left, so a file saved while others remain answers `conflict`. No `auto`: the
 * commit stays the person's own approve press.
 */
export async function resolveConflictFile(
  groupId: string,
  mergeId: number,
  path: string,
  chunks: GitChunkResolution[],
): Promise<GitResolveResult> {
  const data = await call(() =>
    postRequest<Envelope & { result?: { status?: string | null; remaining_conflicts?: unknown } }>(
      `${mergePath(groupId, mergeId)}/resolve`,
      { files: [{ path, chunks: chunks.map((c) => ({ chunk: c.chunk, content: c.content })) }], complete: true },
    ),
  )
  return { status: str(data.result?.status) ?? '', remaining: strList(data.result?.remaining_conflicts) }
}

/**
 * POST /ai-invoke/start for a group conflict (not the branch-merge `ai-resolve`). No `auto`
 * authority. the AI the person picked goes out pinned; none = the server's
 * default chain (the endpoint already takes provider_id / provider_pinned for resolve_conflict).
 */
export async function startConflictAi(groupId: string, mergeId: number, providerId: string | null = null): Promise<string | null> {
  const parts = splitGroupId(groupId)
  if (!parts) throw new GitRequestError(normalizeGitError({ error: { code: 'invalid_request' } }))
  const data = await call(() =>
    postRequest<Envelope & { run_id?: string | null }>(`${API}/ai-invoke/start`, {
      project: parts.project,
      module: parts.module,
      group: parts.group,
      action_scope: 'resolve_conflict',
      mode: 'single',
      merge_id: mergeId,
      ...(providerId ? { provider_id: providerId, provider_pinned: true } : {}),
    }),
  )
  return str(data.run_id)
}

/** POST /ai-invoke/{run}/cancel — the server status after the request (e.g. `finished`). */
export async function cancelAiRun(runId: string): Promise<string | null> {
  const data = await call(() =>
    postRequest<Envelope & { status?: string | null }>(`${API}/ai-invoke/${encodeURIComponent(runId)}/cancel`, {}),
  )
  return str(data.status)
}

// ── Merge review ───────────────────────────────────────────────────────────────────────

interface RawReview {
  review_state?: string | null
  review_fingerprint?: string | null
  changes?: Array<{ path?: string; status?: string | null }> | null
  resolver_provider?: string | null
  reconciliation_kind?: string | null
  can_approve?: boolean
  can_reject?: boolean
}

export async function fetchReview(groupId: string, mergeId: number): Promise<GitReview> {
  const data = await call(() => getRequest<Envelope & { result?: RawReview }>(`${mergePath(groupId, mergeId)}/review`))
  const raw = data.result ?? {}
  return {
    mergeId,
    reviewState: str(raw.review_state),
    fingerprint: str(raw.review_fingerprint),
    changes: (raw.changes ?? [])
      .filter((c) => c && typeof c.path === 'string' && c.path)
      .map((c) => ({ path: toSlashes(c.path as string), status: str(c.status) ?? '' })),
    resolverProvider: str(raw.resolver_provider),
    reconciliationKind: str(raw.reconciliation_kind),
    canApprove: raw.can_approve === true,
    canReject: raw.can_reject === true,
  }
}

interface RawApproveResult {
  status?: string | null
  review_state?: string | null
  reconciliation_kind?: string | null
  errors?: unknown[] | null
}

export async function approveReview(
  groupId: string,
  mergeId: number,
  attemptId: string,
  fingerprint: string,
): Promise<GitApproveResult> {
  const data = await call(() =>
    postRequest<Envelope & { result?: RawApproveResult }>(`${mergePath(groupId, mergeId)}/approve`, {
      attempt_id: attemptId,
      review_fingerprint: fingerprint,
    }),
  )
  const raw = data.result ?? {}
  return {
    status: str(raw.status) ?? '',
    reviewState: str(raw.review_state),
    reconciliationKind: str(raw.reconciliation_kind),
    errorCount: Array.isArray(raw.errors) ? raw.errors.length : 0,
  }
}

/** Reject with the reason and the pinned default AI the server requires (§3.7). */
export async function rejectReview(
  groupId: string,
  mergeId: number,
  reason: string,
  providerId: string,
): Promise<GitRejectResult> {
  const data = await call(() =>
    postRequest<Envelope & { result?: { status?: string | null; resolver_run_id?: string | null } }>(
      `${mergePath(groupId, mergeId)}/reject`,
      { reason, provider_id: providerId, provider_pinned: true },
    ),
  )
  return { status: str(data.result?.status) ?? '', resolverRunId: str(data.result?.resolver_run_id) }
}

export async function fetchProviders(projectId: string): Promise<GitProviders> {
  const data = await call(() =>
    getRequest<Envelope & { providers?: Array<{ id?: string | null; name?: string | null } | null> | null; default_provider_id?: string | null }>(
      `${API}/ai-invoke/providers`,
      { project: projectId },
    ),
  )
  const providers = (data.providers ?? [])
    .map((p) => ({ id: str(p?.id), name: str(p?.name) }))
    .filter((p): p is { id: string; name: string | null } => !!p.id)
    .map((p) => ({ id: p.id, name: p.name ?? p.id }))
  return {
    providerIds: providers.map((p) => p.id),
    defaultProviderId: str(data.default_provider_id),
    providers,
  }
}

// ── Remote apply ───────────────────────────────────────────────────────────────────────

/**
 * POST /groups/{gid}/git/finalize with an explicit action — never the project default and
 * never an omitted action (§3.4). `targetBranch` only goes out for merge / merge_only.
 */
export async function finalizeGroup(
  groupId: string,
  action: GitFinalizeAction,
  targetBranch: string | null,
): Promise<GitFinalizeResult> {
  const body: Record<string, string> = { action }
  if (targetBranch && (action === 'merge' || action === 'merge_only')) body.git_target_branch = targetBranch
  const data = await call(() => postRequest<Envelope & { result?: { status?: string | null } }>(`${groupGit(groupId)}/finalize`, body))
  return { status: str(data.result?.status) ?? '' }
}

export async function pushBranch(projectId: string, branch: string | null): Promise<GitFinalizeResult> {
  const data = await call(() =>
    postRequest<Envelope & { result?: { status?: string | null } }>(`${projectGit(projectId)}/push`, branch ? { branch } : {}),
  )
  return { status: str(data.result?.status) ?? '' }
}

// ── Base checkout changes ──────────────────────────────────────────────────────────────

/** POST base-commit with the explicit path list (new files need it). Blank message is omitted. */
export async function baseCommit(projectId: string, message: string, paths: string[]): Promise<GitBaseCommitResult> {
  const body: Record<string, unknown> = { paths }
  if (message.trim()) body.message = message.trim()
  const data = await call(() =>
    postRequest<Envelope & { result?: { committed?: boolean; remaining?: string[]; remaining_untracked?: string[] } }>(
      `${projectGit(projectId)}/base-commit`,
      body,
    ),
  )
  return {
    committed: data.result?.committed === true,
    remaining: strList(data.result?.remaining),
    remainingUntracked: strList(data.result?.remaining_untracked),
  }
}

type RawFileResults = Envelope & {
  result?: { results?: Array<{ path?: string; result?: string }>; remaining?: string[]; remaining_untracked?: string[] }
}

const fileResults = (raw: RawFileResults): GitBaseFileResult[] =>
  (raw.result?.results ?? [])
    .filter((r) => r && typeof r.path === 'string')
    .map((r) => ({ path: toSlashes(r.path as string), result: str(r.result) ?? '' }))

// base-revert / base-remove answer `ok: false` together with a per-file `result` when one
// of the files failed — that is a result to report, not a request failure.
async function fileCall(request: () => Promise<{ data: RawFileResults; status?: number }>): Promise<RawFileResults> {
  let response
  try {
    response = await request()
  } catch (error) {
    throw new GitRequestError(normalizeGitError(error))
  }
  const data = response.data ?? {}
  if (data.ok === false && !data.result) {
    throw new GitRequestError(normalizeGitError({ response: { status: response.status ?? 200, data } }))
  }
  return data
}

export async function baseRevert(projectId: string, files: string[]): Promise<GitBaseRevertResult> {
  const data = await fileCall(() => postRequest<RawFileResults>(`${projectGit(projectId)}/base-revert`, { files }))
  return { results: fileResults(data), remaining: strList(data.result?.remaining) }
}

/** Deletes untracked Base files for good (there is no committed copy). */
export async function baseRemove(projectId: string, files: string[]): Promise<GitBaseRemoveResult> {
  const data = await fileCall(() => postRequest<RawFileResults>(`${projectGit(projectId)}/base-remove`, { files }))
  return { results: fileResults(data), remainingUntracked: strList(data.result?.remaining_untracked) }
}

// ── Project Git settings ───────────────────────────────────────────


/** GET git/config. */
export async function fetchGitConfig(projectId: string): Promise<GitConfigView> {
  return toConfigView(await call(() => getRequest<RawConfigAnswer>(`${projectGit(projectId)}/config`)))
}

/**
 * PUT git/config with Git on. Only the window's fields and `enabled: true` go out; every other
 * settings field is left unsent so the server keeps what is stored (exclude_unset).
 */
export async function saveGitConfig(projectId: string, input: GitConfigSave): Promise<GitConfigView> {
  const data = await call(() =>
    putRequest<RawConfigAnswer>(`${projectGit(projectId)}/config`, {
      repo_url: input.repoUrl,
      provider: input.provider,
      username: input.username || null,
      secret: input.secret || null,
      base_branch: input.baseBranch,
      enabled: true,
    }),
  )
  return toConfigView(data)
}

/**
 * POST git/test-connection with the window's values, before anything is saved. A blank token
 * goes out as null: the server then tests with the stored one. The server's failure text
 * (git's last stderr line, which can hold the URL) is dropped; only its code is kept.
 */
export async function testGitConnection(projectId: string, input: GitConfigSave): Promise<GitConnectionTest> {
  const data = await call(() =>
    postRequest<
      Envelope & {
        result?: {
          reachable?: boolean | null
          authenticated?: boolean | null
          remote_default_branch?: string | null
          failure?: { code?: string | null } | null
        }
      }
    >(`${projectGit(projectId)}/test-connection`, {
      repo_url: input.repoUrl,
      username: input.username || null,
      secret: input.secret || null,
      base_branch: input.baseBranch,
      provider: input.provider,
    }),
  )
  const raw = data.result ?? {}
  return {
    reachable: typeof raw.reachable === 'boolean' ? raw.reachable : null,
    authenticated: typeof raw.authenticated === 'boolean' ? raw.authenticated : null,
    failureCode: str(raw.failure?.code),
    remoteDefaultBranch: str(raw.remote_default_branch),
  }
}

/** GET git/provision. */
export async function fetchGitProvision(projectId: string): Promise<GitProvisionView | null> {
  const data = await call(() => getRequest<Envelope & { provision?: RawProvisionView | null }>(`${projectGit(projectId)}/provision`))
  return toProvisionView(data.provision)
}

/**
 * POST git/provision (synchronous). A preparation that did not work is an HTTP 200 with
 * `result.status: 'failed'` — the caller decides on `status`, never on the HTTP success alone.
 */
export async function provisionGit(projectId: string): Promise<GitProvisionResult> {
  const data = await call(() =>
    postRequest<
      Envelope & {
        result?: { status?: string | null; mode?: string | null; reason?: string | null; provision?: RawProvisionView | null }
      }
    >(`${projectGit(projectId)}/provision`, {}),
  )
  const raw = data.result ?? {}
  return {
    status: str(raw.status) ?? '',
    mode: str(raw.mode),
    busy: raw.reason === 'git_busy',
    provision: toProvisionView(raw.provision),
  }
}

// ── Group worktree ─────────────────────────────────────────────────
// The manual Git contracts of the current Flow's Group worktree (0066 D#1 §5, D#2 §5-1):
//
//   E1  status      GET   /api/v1/groups/{gid}/git/worktree/status
//   E2  stage       POST  /api/v1/groups/{gid}/git/worktree/stage                 { paths | all, worktree_token? }
//   E3  unstage     POST  /api/v1/groups/{gid}/git/worktree/unstage               { paths | all, worktree_token? }
//   E4  commit      POST  /api/v1/groups/{gid}/git/worktree/commit                { message, index_token? }
//   E5  revert      POST  /api/v1/groups/{gid}/git/worktree/revert                { paths, worktree_token? }
//   E6  remove      POST  /api/v1/groups/{gid}/git/worktree/remove                { paths, worktree_token? }
//   E7  suggest     POST  /api/v1/groups/{gid}/git/worktree/commit-message/suggest { provider_id }
//   E8  merge view  GET   /api/v1/groups/{gid}/git/manual-merge[?target=]
//   E9  merge       POST  /api/v1/groups/{gid}/git/manual-merge                   { target_branch?, push }
//   E10 results     GET   /api/v1/groups/{gid}/git/merge-result
//   E11 push        POST  /api/v1/groups/{gid}/git/merge-result/push              { merge_id, merge_commit }
//   E12 fetch-refs  POST  /api/v1/projects/{pid}/git/fetch-refs                   { group_id? }
//
// Every answer is `{ ok: true, result }`. These are not the Base checkout operations above
// (base-commit / base-revert / base-remove) and never call finalize, /git/push or /git/fetch.
// Server `message` and diagnostic text never enter a model; an error detail keeps only the
// keys the screen reads (worktreeErrorDetails).

const worktreePath = (groupId: string) => `${groupGit(groupId)}/worktree`

export async function fetchGitExecution(groupId: string): Promise<GitExecution | null> {
  return executionOf(await resultOf(() => getRequest<ResultEnvelope>(`${groupGit(groupId)}/execution`)))
}

export async function startGitExecution(groupId: string, input: GitExecutionRequest): Promise<GitExecution> {
  const result = executionOf(await resultOf(() => postRequest<ResultEnvelope>(`${groupGit(groupId)}/execution`, input)))
  if (!result) throw new Error('Invalid Git execution response')
  return result
}

/** E1 — the worktree files split into Stage / working changes, tokens, floor and blockers. */
export async function syncWorktreeRemote(groupId: string, target: string): Promise<{ status: string; mergeId: number | null }> {
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${groupGit(groupId)}/remote-sync`, { target_branch: target }))
  return { status: str(raw.status) ?? '', mergeId: int(raw.merge_id) }
}

export async function updateWorktreeFromBase(groupId: string): Promise<{ status: string; mergeId: number | null }> {
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${worktreePath(groupId)}/update-from-base`, {}))
  return { status: str(raw.status) ?? '', mergeId: int(raw.merge_id) }
}

export async function reconstructWorktree(groupId: string): Promise<{ status: string; mergeId: number | null }> {
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${worktreePath(groupId)}/reconstruct`, {}))
  return { status: str(raw.status) ?? '', mergeId: int(raw.merge_id) }
}

export async function fetchWorktreeStatus(groupId: string): Promise<WorktreeStatus> {
  const raw = await resultOf(() => getRequest<ResultEnvelope>(`${worktreePath(groupId)}/status`))
  return toWorktreeStatus(raw, groupId)
}

async function changeIndex(
  groupId: string,
  op: 'stage' | 'unstage',
  selection: WorktreeSelection,
  worktreeToken: string | null,
): Promise<WorktreeStageResult> {
  const raw = await resultOf(() =>
    postRequest<ResultEnvelope>(`${worktreePath(groupId)}/${op}`, selectionBody(selection, worktreeToken)),
  )
  const skipped = isRecord(raw.skipped) ? raw.skipped : {}
  return {
    applied: strList(raw.applied),
    appliedHiddenCount: num(raw.applied_hidden_count) ?? 0,
    skipped: {
      managed: num(skipped.managed) ?? 0,
      hidden: num(skipped.hidden) ?? 0,
      excludedNew: num(skipped.excluded_new) ?? 0,
      unsupported: num(skipped.unsupported) ?? 0,
    },
    ...statusAfter(raw, groupId),
  }
}

/** E2 — Stage the given paths, or every stageable entry (`all`). */
export function stageWorktree(
  groupId: string,
  selection: WorktreeSelection,
  worktreeToken: string | null,
): Promise<WorktreeStageResult> {
  return changeIndex(groupId, 'stage', selection, worktreeToken)
}

/** E3 — Unstage the given paths, or everything staged (`all`, hidden entries included). */
export function unstageWorktree(
  groupId: string,
  selection: WorktreeSelection,
  worktreeToken: string | null,
): Promise<WorktreeStageResult> {
  return changeIndex(groupId, 'unstage', selection, worktreeToken)
}

/**
 * E4 — commit exactly what is staged in the Group worktree (no Base, no merge, no push). The
 * message goes out as typed: the server normalizes it and is the one that refuses a blank one. `styled`: an AI draft
 * in my commit message style, whose lines the server keeps.
 */
export async function commitWorktree(groupId: string, message: string, indexToken: string | null, styled = false): Promise<WorktreeCommitResult> {
  const body: Record<string, unknown> = { message }
  if (styled) body.styled = true
  if (indexToken) body.index_token = indexToken
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${worktreePath(groupId)}/commit`, body))
  const paths = strList(raw.committed_paths)
  return {
    commitSha: str(raw.commit_sha),
    commit: str(raw.commit),
    subject: str(raw.subject),
    committedPaths: paths,
    committedCount: num(raw.committed_count) ?? paths.length,
    ...statusAfter(raw, groupId),
  }
}

async function changeFiles(
  groupId: string,
  op: 'revert' | 'remove',
  paths: string[],
  worktreeToken: string | null,
): Promise<WorktreeFilesResult> {
  const body: Record<string, unknown> = { paths: paths.map(toSlashes) }
  if (worktreeToken) body.worktree_token = worktreeToken
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${worktreePath(groupId)}/${op}`, body))
  return {
    results: records(raw.results)
      .map((r) => ({ path: pathOrNull(r.path), result: str(r.result) ?? '' }))
      .filter((r): r is WorktreeFileResult => r.path !== null),
    ...statusAfter(raw, groupId),
  }
}

/** E5 — put existing paths back to their HEAD content. */
export function revertWorktree(groupId: string, paths: string[], worktreeToken: string | null): Promise<WorktreeFilesResult> {
  return changeFiles(groupId, 'revert', paths, worktreeToken)
}

/** E6 — delete new paths (there is no committed copy to go back to). */
export function removeWorktreeFiles(groupId: string, paths: string[], worktreeToken: string | null): Promise<WorktreeFilesResult> {
  return changeFiles(groupId, 'remove', paths, worktreeToken)
}

/** E7 — an AI draft of the commit message from the staged snapshot. Commits nothing. */
export async function suggestWorktreeCommitMessage(groupId: string, providerId: string): Promise<WorktreeCommitSuggestion> {
  const raw = await resultOf(() =>
    postRequest<ResultEnvelope>(`${worktreePath(groupId)}/commit-message/suggest`, { provider_id: providerId }),
  )
  return {
    suggested: str(raw.suggested) ?? '',
    ...(raw.styled === true ? { styled: true as const } : {}),
    providerId: str(raw.provider_id),
    stagedCount: num(raw.staged_count),
    inputTruncated: flag(raw.input_truncated),
    head: str(raw.head),
    indexToken: str(raw.index_token),
  }
}

// ── Manual merge (E8 / E9) ──

/** E8 — whether a merge would be admitted now, into which targets, and what it would carry. */
export async function fetchManualMerge(groupId: string, target: string | null): Promise<ManualMergeView> {
  const raw = await resultOf(() =>
    target
      ? getRequest<ResultEnvelope>(`${groupGit(groupId)}/manual-merge`, { target })
      : getRequest<ResultEnvelope>(`${groupGit(groupId)}/manual-merge`),
  )
  return toManualMergeView(raw)
}

/**
 * E9 — merge the group into `target` (null = its work base), and push that target when `push`.
 * The branch name is only ever one the server listed in E8 `targets`.
 */
export async function requestManualMerge(groupId: string, target: string | null, push: boolean): Promise<ManualMergeResult> {
  const body: Record<string, unknown> = { push }
  if (target) body.target_branch = target
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${groupGit(groupId)}/manual-merge`, body))
  const visibleConflicts = Array.isArray(raw.conflict_files) ? raw.conflict_files.length : 0
  return {
    status: str(raw.status) ?? '',
    groupStatus: str(raw.group_status),
    worktreeKept: flag(raw.worktree_kept),
    action: str(raw.action),
    targetBranch: str(raw.target_branch),
    mergeCommit: str(raw.merge_commit),
    mergeCommitSha: str(raw.merge_commit_sha),
    pushed: flag(raw.pushed),
    recovered: flag(raw.recovered),
    mergeId: int(raw.merge_id),
    // The paths are not kept: the conflict card reads its own session.
    conflictFileCount: visibleConflicts + (num(raw.hidden_conflict_count) ?? 0),
    excludedArtifactCount: num(raw.excluded_artifact_count),
    jobId: idOrNull(raw.job_id),
  }
}

// ── Merge results and follow-up push (E10 / E11) ──

/** E10 — the latest completed manual merge of each target, and which can still be pushed. */
export async function fetchMergeResults(groupId: string): Promise<MergeResultsView> {
  const raw = await resultOf(() => getRequest<ResultEnvelope>(`${groupGit(groupId)}/merge-result`))
  return toMergeResultsView(raw)
}

/**
 * E11 — push the target of one recorded merge. Only the record (`merge_id`) and its merge
 * commit go out: the server settles the branch from the record, never from the client.
 */
export async function pushMergeResult(groupId: string, mergeId: number, mergeCommit: string): Promise<MergeResultPushResult> {
  const raw = await resultOf(() =>
    postRequest<ResultEnvelope>(`${groupGit(groupId)}/merge-result/push`, { merge_id: mergeId, merge_commit: mergeCommit }),
  )
  return {
    pushedRef: str(raw.pushed_ref),
    pushedHead: str(raw.pushed_head),
    targetBranch: str(raw.target_branch),
    isProjectBase: flag(raw.is_project_base),
    mergeId: int(raw.merge_id),
    mergeCommit: str(raw.merge_commit),
    alreadyPublished: flag(raw.already_published),
    jobId: idOrNull(raw.job_id),
    phase: str(raw.phase),
  }
}

/** Rollback of the local merges origin did not take: preview, then run with the tip the preview showed. */
export async function fetchMergeRollback(groupId: string, target: string | null): Promise<MergeRollbackView> {
  const raw = await resultOf(() => target
    ? getRequest<ResultEnvelope>(`${groupGit(groupId)}/merge-result/rollback`, { target })
    : getRequest<ResultEnvelope>(`${groupGit(groupId)}/merge-result/rollback`))
  return {
    targetBranch: str(raw.target_branch) ?? target ?? '',
    available: flag(raw.available),
    reason: str(raw.reason),
    localTip: str(raw.local_tip),
    commitsTruncated: flag(raw.commits_truncated),
    aheadCount: num(raw.local_ahead_count),
    commits: records(raw.commits).map(c => ({
      sha: str(c.sha) ?? '', subject: strOrNull(c.subject) ?? '', merge: flag(c.merge), groupId: str(c.group_id), commitCount: num(c.commit_count),
    })),
    otherFlows: records(raw.other_flows).map(f => ({ groupId: str(f.group_id) ?? '', commitCount: num(f.commit_count) ?? 0 })),
  }
}

export async function rollbackMergeResult(groupId: string, target: string | null, expectedLocalTip: string): Promise<MergeRollbackResult> {
  const body: Record<string, unknown> = { expected_local_tip: expectedLocalTip }
  if (target) body.target_branch = target
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${groupGit(groupId)}/merge-result/rollback`, body))
  return { targetBranch: str(raw.target_branch) ?? target ?? '', removedCount: num(raw.removed_count) ?? 0 }
}

// ── Fetch-only refresh (E12) ──

/**
 * E12 — refresh the remote-tracking refs only (no local branch, Base checkout or worktree
 * moves). With a group id the answer also carries that group's remote state.
 */
export async function fetchRefs(projectId: string, groupId: string | null): Promise<RefsFetchResult> {
  const raw = await resultOf(() => postRequest<ResultEnvelope>(`${projectGit(projectId)}/fetch-refs`, groupId ? { group_id: groupId } : {}))
  return {
    fetched: flag(raw.fetched),
    baseBranch: str(raw.base_branch),
    aheadCount: num(raw.ahead_count),
    behindCount: num(raw.behind_count),
    group: toRefsFetchGroup(raw.group),
  }
}
