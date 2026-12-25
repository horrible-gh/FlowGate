// The branch side of the Git station: the groups of the branch list, what may be done with a branch, how many commits a
// merge would bring, the small window's views, and following the pointer for what is dragged.
import type { GitIconName } from './GitIcon.vue'
import { flowNumber, reached, type StationPick } from './stationGraph'
import type { StationBase, StationBranch, StationCommit, StationFlow, StationFlowState, StationHistory, StationMerge } from './stationWire'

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

/** Why an action is off, or null for one that can run. */
export interface Blocked {
  /** A key of the `blocked` texts. */
  blocked: string | null
  /** How many commits it is about; left out while that is not known. */
  count?: number
}

const UNMERGED = 'branch_unmerged_commits'

/** The reason as every place says it; the plain one for a reason this screen does not know. */
export function blockedText({ blocked, count }: Blocked, say: (key: string, values: Record<string, unknown>) => string, known: (key: string) => boolean): string {
  if (!blocked) return ''
  // These two stand beside the `blocked` texts; the bar says the first one too.
  if (blocked === 'no_remote' || blocked === 'merge_running') return say(`gui.git.station.${blocked}`, {})
  if (blocked === UNMERGED && count) return say('gui.git.station.blocked.branch_unmerged_count', { n: count })
  return say(known(`gui.git.station.blocked.${blocked}`) ? `gui.git.station.blocked.${blocked}` : 'gui.git.station.blocked.unknown', {})
}

export interface BranchAction extends Blocked {
  op: BranchOp
}

/** What the graph, the lists and the small window offer for a pick. */
export type StationOp = BranchOp | 'open_flow' | 'copy'

export interface PickAction extends Blocked {
  op: StationOp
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
  | { kind: 'menu'; pick: StationPick }
  /** The branches that can be the base. */
  | { kind: 'base' }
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
  // The base is counted against origin, every other branch against the base. One on origin alone has no numbers in the list.
  const counts = group === 'base' ? history?.projectBase : branch.kind === 'remote_only' ? null : branch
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
  return !!history?.projectBase.remoteTip || !!history?.refs.some((ref) => ref.kind === 'remote') || branches.some((branch) => branch.hasRemote)
}

/** Fetch and push of the project's base; none without an origin. */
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
  const kept = branch.canDelete ? null : branch.deleteBlocked ?? 'unknown'
  return [
    ...(rights.merge && canMerge(branch) ? [{ op: 'merge' as const, blocked: null }] : []),
    ...(rights.edit && branch.canBeSource ? [{ op: 'create' as const, blocked: null }] : []),
    ...(rights.edit ? [{ op: 'delete' as const, blocked: kept, ...(kept === UNMERGED && branch.ahead ? { count: branch.ahead } : {}) }] : []),
  ]
}

/** How many commits `source` has that `target` lacks; null when the pages read so far cannot tell. */
export function commitsBetween(history: StationHistory | null, source: string, target: string): number | null {
  const tipOf = (name: string): string | null => history?.refs.find((ref) => ref.kind !== 'remote' && ref.name === name)?.tip ?? null
  return commitsSince(history, tipOf(source), tipOf(target))
}

/** How many commits `from` reaches that `into` does not; null when the pages read so far cannot tell. */
export function commitsSince(history: StationHistory | null, from: string | null, into: string | null): number | null {
  if (!history) return null
  const byId = new Map(history.commits.map((commit) => [commit.sha, commit]))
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

/** The commits of the project base's own line that origin does not have, the newest first: what a push takes along. */
export function unpushedCommits(history: StationHistory | null): StationCommit[] {
  if (!history?.projectBase.remoteTip) return []
  const byId = new Map(history.commits.map((commit) => [commit.sha, commit]))
  const sent = reached(byId, history.projectBase.remoteTip)
  const list: StationCommit[] = []
  for (let commit = byId.get(history.projectBase.tip ?? ''); commit && !sent.has(commit.sha); commit = byId.get(commit.parents[0] ?? '')) list.push(commit)
  return list
}

/** What git does not take in a branch name (git check-ref-format). */
const BAD_NAME = /^[-/]|\/$|\/\/|\.\.|\.$|(?:^|\/)\.|\.lock(?:\/|$)|@\{|^@$|[\u0000-\u0020\u007e\u007f^:?*[\\]/

/** Why a new branch cannot have this name (a key of the `error` texts), or null. */
export function nameError(name: string, branches: readonly StationBranch[]): string | null {
  if (name.startsWith('fg/') || name === 'HEAD') return 'branch_name_reserved_namespace'
  if (BAD_NAME.test(name)) return 'branch_ref_format_invalid'
  return branches.some((branch) => branch.name === name) ? 'branch_name_exists' : null
}

/** The px of the screen that one px inside `element` takes: the whole app may be drawn larger. */
export const zoomOf = (element: HTMLElement): number => element.getBoundingClientRect().width / element.offsetWidth || 1

/** Follow the pointer from a press until it is let go. `move` gets the way it went; the answer stops it early. */
export function followPointer(event: PointerEvent, zoom: number, move: (x: number, y: number) => void, end?: () => void): () => void {
  const onMove = (next: PointerEvent): void => move((next.clientX - event.clientX) / zoom, (next.clientY - event.clientY) / zoom)
  function stop(): void {
    document.removeEventListener('pointermove', onMove)
    document.removeEventListener('pointerup', onEnd)
    document.removeEventListener('pointercancel', onEnd)
  }
  function onEnd(): void { stop(); end?.() }
  document.addEventListener('pointermove', onMove)
  document.addEventListener('pointerup', onEnd)
  document.addEventListener('pointercancel', onEnd)
  return stop
}

/** What the actions of a pick depend on. */
export interface PickScope {
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  history: StationHistory | null
  /** The project has an origin; null while that is not known. */
  remote: boolean | null
  rights: StationRights
}

/** The Flow a pick is, or the one its commit belongs to. */
export function flowOfPick(pick: StationPick, history: StationHistory | null): StationFlow | null {
  if (pick.kind === 'branch') return null
  const groupId = pick.kind === 'flow' ? pick.groupId : history?.commits.find((commit) => commit.sha === pick.sha)?.groupId
  return history?.flows.find((flow) => flow.groupId === groupId) ?? null
}

/** What an action of a pick is called, in the menu and on the icons of a row. `base` is the name of the chosen base. */
export function opLabel(op: StationOp, pick: StationPick, history: StationHistory | null, base: string | undefined, word: (key: string) => string): string {
  if (op === 'open_flow') {
    const flow = flowOfPick(pick, history)
    return `${flow ? flowNumber(flow) : ''} ${word(op)}`.trim()
  }
  if (op === 'create') return word('create_here')
  if (op === 'copy') return word('copy_commit')
  return word(op === 'merge' && pick.kind === 'branch' && !pick.remote && pick.name === base ? 'merge_here' : op)
}

/** What may be done with a pick, in the order of the menu, without what the person has no permission for. */
export function pickActions(pick: StationPick, { branches, merges, history, remote, rights }: PickScope): PickAction[] {
  if (pick.kind !== 'branch') {
    return [
      ...(flowOfPick(pick, history) ? [{ op: 'open_flow' as const, blocked: null }] : []),
      ...(pick.sha ? [{ op: 'copy' as const, blocked: null }] : []),
    ]
  }
  const branch = branches.find((row) => row.name === pick.name && (row.kind === 'remote_only') === pick.remote)
  if (!branch) return []
  const held = isMerging(merges, branch.name)
  // The server's word for a branch in an open merge is `branch_in_use`; any other reason of it stays.
  const own = branchActions(branch, rights).map((action) => (
    held && (action.op === 'merge' || action.op === 'delete') && (!action.blocked || action.blocked === 'branch_in_use') ? { op: action.op, blocked: 'merge_running' } : action))
  if (branch.kind !== 'base') return own
  const sync = syncActions(history?.projectBase ?? null, remote !== null, rights).map(({ op, blocked }) => ({ op, blocked: remote ? blocked : 'no_remote' }))
  // The base is never deleted from here.
  return [...own.filter(({ op }) => op !== 'delete'), ...sync]
}
