// The answers the Git station reads, the commit history (GET /projects/{pid}/git/history) and the branches
// (GET /projects/{pid}/git/branches): their models and the conversion from the server's names. The requests are in api.ts.
import { flag, int, isRecord, records, str, strings } from './apiWire'

export const FLOW_STATES = ['conflict', 'failed', 'merging', 'waiting', 'working', 'merged'] as const
export type StationFlowState = (typeof FLOW_STATES)[number]

const COMMIT_KINDS = ['commit', 'flow_merge', 'branch_merge', 'internal_merge'] as const
export type StationCommitKind = (typeof COMMIT_KINDS)[number]

const REF_KINDS = ['base', 'local', 'flow', 'remote'] as const
export type StationRefKind = (typeof REF_KINDS)[number]

export interface StationBase {
  branch: string
  tip: string | null
  /** Where origin has the base; null without a remote. */
  remoteTip: string | null
  /** Against origin's base; null when it cannot be measured. */
  ahead: number | null
  behind: number | null
}

export interface StationRef {
  name: string
  kind: StationRefKind
  tip: string
  groupId: string | null
  /** The branch its numbers are against; null for none. */
  comparedTo: string | null
  /** Against that branch; null when it cannot be measured. */
  ahead: number | null
  behind: number | null
  /** It left before the project's base came to where it is, and is not in the first base. */
  old: boolean
}

export interface StationFlow {
  groupId: string
  flowNo: number | null
  title: string
  branch: string | null
  /** The branch it was started from. */
  workBase: string | null
  /** null for a state this screen does not know. */
  state: StationFlowState | null
  archived: boolean
  /** All of its work is in the branch it was started from. */
  merged: boolean
  old: boolean
}

export interface StationCommit {
  sha: string
  parents: string[]
  subject: string
  committedAt: string | null
  kind: StationCommitKind
  /** The merge on the base's first-parent line that brought this commit in; null on that line or while unmerged. */
  landedBy: string | null
  groupId: string | null
}

export interface StationHistory {
  /** The base the history was read for. */
  base: StationBase
  /** The project's own base, which fetch and push work on. */
  projectBase: StationBase
  /** The base of a history that is read without naming one. */
  defaultBase: string
  /** The branches that can be the base. */
  baseChoices: string[]
  refs: StationRef[]
  flows: StationFlow[]
  /** Children always before their parents. */
  commits: StationCommit[]
  nextCursor: string | null
}

const oneOf = <T extends string>(known: readonly T[], value: unknown): T | null => known.find((item) => item === value) ?? null

function toCommit(raw: Record<string, unknown>): StationCommit[] {
  const sha = str(raw.sha)
  if (!sha) return []
  return [{
    sha,
    parents: strings(raw.parents),
    subject: str(raw.subject) ?? '',
    committedAt: str(raw.committed_at),
    kind: oneOf(COMMIT_KINDS, raw.kind) ?? 'commit',
    landedBy: str(raw.landed_by),
    groupId: str(raw.group_id),
  }]
}

function toRef(raw: Record<string, unknown>): StationRef[] {
  const name = str(raw.name)
  const tip = str(raw.tip)
  const kind = oneOf(REF_KINDS, raw.kind)
  if (!name || !tip || !kind) return []
  return [{ name, kind, tip, groupId: str(raw.group_id), comparedTo: str(raw.compared_to), ahead: int(raw.ahead), behind: int(raw.behind), old: flag(raw.old) }]
}

function toFlow(raw: Record<string, unknown>): StationFlow[] {
  const groupId = str(raw.group_id)
  if (!groupId) return []
  return [{
    groupId,
    flowNo: int(raw.flow_no),
    title: str(raw.title) ?? '',
    branch: str(raw.branch),
    workBase: str(raw.work_base),
    state: oneOf(FLOW_STATES, raw.state),
    archived: flag(raw.archived),
    merged: flag(raw.merged),
    old: flag(raw.old),
  }]
}

const toBase = (raw: Record<string, unknown>): StationBase => ({
  branch: str(raw.branch) ?? '',
  tip: str(raw.tip),
  remoteTip: str(raw.remote_tip),
  ahead: int(raw.ahead),
  behind: int(raw.behind),
})

export function toStationHistory(raw: Record<string, unknown>): StationHistory {
  if (!isRecord(raw.base) || !Array.isArray(raw.commits)) throw new Error('invalid_history_response')
  const base = toBase(raw.base)
  return {
    base,
    projectBase: isRecord(raw.project_base) ? toBase(raw.project_base) : base,
    defaultBase: str(raw.default_base) ?? base.branch,
    baseChoices: strings(raw.base_choices),
    refs: records(raw.refs).flatMap(toRef),
    flows: records(raw.flows).flatMap(toFlow),
    commits: records(raw.commits).flatMap(toCommit),
    nextCursor: str(raw.next_cursor),
  }
}

/** The history with its next page: the page's own refs and flows are the newer reading. */
export function joinHistory(history: StationHistory, page: StationHistory): StationHistory {
  const known = new Set(history.commits.map((commit) => commit.sha))
  return { ...page, commits: [...history.commits, ...page.commits.filter((commit) => !known.has(commit.sha))] }
}

export interface StationBranch {
  name: string
  /** The server's kind: base, local, internal_slot, internal_attempt, external_worktree or remote_only. */
  kind: string
  /** A new branch or a merge may start from it. */
  canBeSource: boolean
  /** Against the base; null when it is not measured. */
  ahead: number | null
  behind: number | null
  canDelete: boolean
  /** The server's code for why it cannot be deleted. */
  deleteBlocked: string | null
  hasRemote: boolean
  /** The Flow that works on it. */
  groupId: string | null
}

/** A branch merge that is still open on the server. */
export interface StationMerge {
  mergeId: number
  source: string
  target: string
  state: string
  /** Files still in conflict; null when the server did not say. */
  conflicts: number | null
}

export interface StationCatalog {
  branches: StationBranch[]
  merges: StationMerge[]
}

export interface StationFetch {
  /** The base moved up to origin's. */
  advanced: boolean
  ahead: number | null
  behind: number | null
}

/** An open merge of the branch list, or of a merge request that stopped (it has the state as `status`). */
export function toStationMerge(raw: Record<string, unknown>): StationMerge[] {
  const mergeId = int(raw.merge_id)
  if (mergeId === null) return []
  const files = int(raw.file_count)
  const resolved = int(raw.resolved_count)
  // The answer of a merge that has just stopped lists the files instead of counting them.
  const listed = Array.isArray(raw.remaining_conflicts) ? raw.remaining_conflicts.length : null
  return [{
    mergeId,
    source: str(raw.source_branch) ?? '',
    target: str(raw.target_branch) ?? '',
    state: str(raw.state) ?? str(raw.status) ?? '',
    conflicts: files === null || resolved === null ? listed : files - resolved,
  }]
}

export function toStationCatalog(raw: Record<string, unknown>): StationCatalog {
  const rows = raw.branches
  if (!Array.isArray(rows) || rows.some((row) => !isRecord(row) || typeof row.name !== 'string' || typeof row.kind !== 'string')) throw new Error('invalid_branch_response')
  return {
    branches: records(rows).map((row) => ({
      name: row.name as string,
      kind: row.kind as string,
      canBeSource: flag(row.can_be_create_source),
      ahead: int(row.ahead_of_base),
      behind: int(row.behind_base),
      canDelete: flag(row.can_delete),
      deleteBlocked: str(row.delete_blocked_reason),
      hasRemote: flag(row.has_remote_counterpart),
      groupId: str(row.connected_group_id),
    })),
    merges: records(raw.open_branch_merges).flatMap(toStationMerge),
  }
}
