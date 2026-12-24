// The branch side of the Git station: the groups of the branch list, what may be done with a branch, how many commits a
// merge would bring, and the small window's views. Pure functions over the server's answers.
import type { GitIconName } from './GitIcon.vue'
import { reached } from './stationGraph'
import type { StationBase, StationBranch, StationFlow, StationFlowState, StationHistory, StationMerge } from './stationWire'

export type BranchGroup = 'base' | 'local' | 'remote' | 'managed'
export const BRANCH_GROUPS: readonly BranchGroup[] = ['base', 'local', 'remote', 'managed']

export interface BranchRow {
  name: string
  /** null for a Flow whose branch was never made. */
  branch: StationBranch | null
  flow: StationFlow | null
  /** Only the states the list marks. */
  state: StationFlowState | null
  ahead: number | null
  behind: number | null
}

/** What the person may do in this project, one permission each. */
export interface StationRights {
  edit: boolean
  merge: boolean
  fetch: boolean
}

export type BranchOp = 'merge' | 'create' | 'import' | 'delete' | 'fetch' | 'push'

export const OP_ICONS: Record<StationOp | 'abort', GitIconName> = { merge: 'merging', create: 'add', import: 'fetch', delete: 'trash', fetch: 'fetch', push: 'push', abort: 'x', open_flow: 'designer', copy: 'copy' }

/** The text key of a reason; the plain one for a reason this screen does not know. */
export const blockedKey = (code: string, known: (key: string) => boolean): string =>
  known(`gui.git.station.blocked.${code}`) ? `gui.git.station.blocked.${code}` : 'gui.git.station.blocked.unknown'

export interface BranchAction {
  op: BranchOp
  /** Why it is off (a key of the `blocked` texts), or null. */
  blocked: string | null
}

/** What the graph, the lists and the small window offer for a pick. */
export type StationOp = BranchOp | 'open_flow' | 'copy'

export interface PickAction {
  op: StationOp
  /** Why it is off (a key of the `blocked` texts), or null. */
  blocked: string | null
}

/** Where a menu opens: the pressed element, or the pointer in viewport px. */
export type MenuPlace = HTMLElement | { x: number; y: number }

export type StationRequest =
  | { op: 'create'; name: string; source: string }
  | { op: 'import'; name: string }
  | { op: 'delete'; name: string }
  | { op: 'merge'; source: string; target: string; push: boolean }
  | { op: 'abort'; merge: StationMerge }
  | { op: 'push' }
  | { op: 'fetch' }

/** The two branches of the merge being set up; an empty name is not chosen yet. */
export interface MergeEnds {
  source: string
  target: string
}

/** What the small window beside a pressed button shows. */
export type StationPopup =
  | { kind: 'menu'; branch: StationBranch }
  | { kind: 'create'; from: string }
  | ({ kind: 'merge' } & MergeEnds)
  | { kind: 'delete'; branch: StationBranch }
  | { kind: 'push' }
  | { kind: 'abort'; merge: StationMerge }
  /** Origin was read, but the base could not move up to it. */
  | { kind: 'behind'; ahead: number | null; behind: number }
  /** A refusal that has no window of its own to show in. */
  | { kind: 'refused'; op: StationRequest['op'] }

/** Where the pressed button is, in px of the station. */
export interface PopupPlace {
  left: number
  top: number
  bottom: number
}

const MARKED: readonly (StationFlowState | null)[] = ['conflict', 'failed', 'merging']
/** States of an open merge that a conflict holds; `interrupted` is one whose workspace was lost, which can only be given up. */
const STOPPED: readonly string[] = ['conflict', 'conflict_remaining', 'interrupted']

export const isStopped = (merge: StationMerge): boolean => STOPPED.includes(merge.state)

export const isMerging = (merges: readonly StationMerge[], name: string): boolean => merges.some((merge) => merge.source === name || merge.target === name)

export function groupOf(branch: StationBranch): BranchGroup {
  if (branch.kind === 'base') return 'base'
  if (branch.name.startsWith('fg/') || branch.kind.startsWith('internal_')) return 'managed'
  return branch.kind === 'remote_only' ? 'remote' : 'local'
}

/** The base and the ordinary branches: what a merge goes between. */
export const canMerge = (branch: StationBranch): boolean => branch.canBeSource && ['base', 'local'].includes(groupOf(branch))

export const baseOf = (branches: readonly StationBranch[]): StationBranch | null => branches.find((branch) => branch.kind === 'base') ?? null

function rowOf(branch: StationBranch, merges: readonly StationMerge[], history: StationHistory | null): BranchRow {
  const group = groupOf(branch)
  const flow = group === 'managed' ? history?.flows.find((item) => (branch.groupId ? item.groupId === branch.groupId : item.branch === branch.name)) ?? null : null
  const state = flow ? flow.state : (group === 'base' || group === 'local') && isMerging(merges, branch.name) ? 'merging' : null
  // The base is counted against origin, every other branch against the base.
  const counts = group === 'base' ? history?.base : branch
  return { name: branch.name, branch, flow, state: MARKED.includes(state) ? state : null, ahead: counts?.ahead ?? null, behind: counts?.behind ?? null }
}

/** The groups that hold a branch the search finds, in their fixed order. */
export function branchGroups(
  branches: readonly StationBranch[], merges: readonly StationMerge[], history: StationHistory | null, search: string,
): Array<{ group: BranchGroup; rows: BranchRow[] }> {
  const rows = branches.map((branch) => ({ group: groupOf(branch), row: rowOf(branch, merges, history) }))
  const shown = new Set(rows.map(({ row }) => row.flow?.groupId))
  for (const flow of history?.flows ?? []) {
    if (flow.state === 'failed' && !shown.has(flow.groupId)) {
      rows.push({ group: 'managed', row: { name: flow.branch ?? flow.groupId, branch: null, flow, state: 'failed', ahead: null, behind: null } })
    }
  }
  const wanted = search.trim().toLowerCase()
  const found = ({ name, flow }: BranchRow): boolean => `${name} ${flow ? `F${flow.flowNo ?? ''} ${flow.title}` : ''}`.toLowerCase().includes(wanted)
  return BRANCH_GROUPS.flatMap((group) => {
    const own = rows.filter((item) => item.group === group && found(item.row)).map((item) => item.row)
    // The newest Flow first; every other branch by its name.
    own.sort((a, b) => (b.flow?.flowNo ?? -1) - (a.flow?.flowNo ?? -1) || a.name.localeCompare(b.name))
    return own.length ? [{ group, rows: own }] : []
  })
}

/** Whether the project's Git settings name a remote repository, or why that is not known. */
export type RemoteSetting = boolean | 'unread' | 'failed'

/** The project has an origin. The settings decide; the branches of origin, which outlive a removed address, only when the settings cannot be read. */
export function hasRemote(setting: RemoteSetting, branches: readonly StationBranch[], history: StationHistory | null): boolean {
  if (setting !== 'failed') return setting === true
  return !!history?.base.remoteTip || !!history?.refs.some((ref) => ref.kind === 'remote') || branches.some((branch) => branch.hasRemote)
}

/** Fetch and push of the base; none without an origin. */
export function syncActions(base: StationBase | null, remote: boolean, rights: StationRights): BranchAction[] {
  if (!remote || !base) return []
  return [
    ...(rights.fetch ? [{ op: 'fetch' as const, blocked: null }] : []),
    ...(rights.merge ? [{ op: 'push' as const, blocked: (base.behind ?? 0) > 0 ? 'behind' : base.ahead === 0 ? 'no_commits' : null }] : []),
  ]
}

/** What may be done with a branch, without what the person has no permission for. FlowGate's own branches have nothing. */
export function branchActions(branch: StationBranch, rights: StationRights): BranchAction[] {
  const group = groupOf(branch)
  if (group === 'managed') return []
  if (group === 'remote') return rights.edit ? [{ op: 'import', blocked: null }] : []
  return [
    ...(rights.merge && canMerge(branch) ? [{ op: 'merge' as const, blocked: null }] : []),
    ...(rights.edit && branch.canBeSource ? [{ op: 'create' as const, blocked: null }] : []),
    ...(rights.edit ? [{ op: 'delete' as const, blocked: branch.canDelete ? null : branch.deleteBlocked ?? 'unknown' }] : []),
  ]
}

/** How many commits `source` has that `target` lacks; null when the pages read so far cannot tell. */
export function commitsBetween(history: StationHistory | null, source: string, target: string): number | null {
  if (!history) return null
  const tipOf = (name: string): string | null => history.refs.find((ref) => ref.kind !== 'remote' && ref.name === name)?.tip ?? null
  const byId = new Map(history.commits.map((commit) => [commit.sha, commit]))
  const from = tipOf(source)
  const into = tipOf(target)
  if (!from || !into || !byId.has(into)) return null
  const had = reached(byId, into)
  for (const sha of [...had]) for (const parent of byId.get(sha)!.parents) had.add(parent)
  const seen = new Set<string>()
  const open = [from]
  while (open.length) {
    const sha = open.pop()!
    if (had.has(sha) || seen.has(sha)) continue
    const commit = byId.get(sha)
    if (!commit) return null
    seen.add(sha)
    open.push(...commit.parents)
  }
  return seen.size
}
