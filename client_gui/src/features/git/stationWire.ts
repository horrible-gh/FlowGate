// The commit history answer of the Git station (GET /projects/{pid}/git/history): its model and the conversion from the
// server's names. The request itself is in api.ts.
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
}

export interface StationFlow {
  groupId: string
  flowNo: number | null
  title: string
  branch: string | null
  /** null for a state this screen does not know. */
  state: StationFlowState | null
  archived: boolean
}

export interface StationCommit {
  sha: string
  parents: string[]
  subject: string
  author: string
  committedAt: string | null
  kind: StationCommitKind
  /** The merge on the base's first-parent line that brought this commit in; null on that line or while unmerged. */
  landedBy: string | null
  groupId: string | null
}

export interface StationHistory {
  base: StationBase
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
    author: str(raw.author) ?? '',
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
  return name && tip && kind ? [{ name, kind, tip, groupId: str(raw.group_id) }] : []
}

function toFlow(raw: Record<string, unknown>): StationFlow[] {
  const groupId = str(raw.group_id)
  if (!groupId) return []
  return [{
    groupId,
    flowNo: int(raw.flow_no),
    title: str(raw.title) ?? '',
    branch: str(raw.branch),
    state: oneOf(FLOW_STATES, raw.state),
    archived: flag(raw.archived),
  }]
}

export function toStationHistory(raw: Record<string, unknown>): StationHistory {
  const base = raw.base
  if (!isRecord(base) || !Array.isArray(raw.commits)) throw new Error('invalid_history_response')
  return {
    base: {
      branch: str(base.branch) ?? '',
      tip: str(base.tip),
      remoteTip: str(base.remote_tip),
      ahead: int(base.ahead),
      behind: int(base.behind),
    },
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
