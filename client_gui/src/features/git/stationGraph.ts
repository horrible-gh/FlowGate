// The rows of the Git station graph: which commits show, what a folded merge holds, and the lanes and lines beside them.
// Pure functions over the history answer; nothing here touches the screen.
import type { StationCommit, StationFlow, StationFlowState, StationHistory, StationRef, StationRefKind } from './stationWire'

/** `flow`: what a merge into the base brought in is folded into its row. `all`: every commit as it is. */
export type GraphMode = 'flow' | 'all'

/** What the person picked, on the graph or in the branch list. */
export type StationPick =
  | { kind: 'commit'; sha: string }
  | { kind: 'flow'; groupId: string; /** The merge row it was picked on. */ sha?: string }
  | { kind: 'branch'; name: string; remote: boolean }

/** One line of a row: `in` ends at the dot (upper half), `out` leaves it (lower half), `pass` runs through. */
export interface GraphLine {
  part: 'in' | 'out' | 'pass'
  from: number
  to: number
  /** The lane whose colour the line has. */
  color: number
}

export interface GraphLabel {
  name: string
  kind: StationRefKind
  text: string
  flow: StationFlow | null
  /** The Flow's state, unless the row itself already shows it. */
  state: StationFlowState | null
}

export interface GraphRow {
  commit: StationCommit
  lane: number
  lines: GraphLine[]
  /** Lanes this row's lines reach. */
  width: number
  /** The Flow a merge row brought in, when the answer knows it. */
  flow: StationFlow | null
  state: StationFlowState | null
  labels: GraphLabel[]
  /** A commit shown inside its opened merge. */
  child: boolean
  expandable: boolean
  expanded: boolean
  /** A merged side whose commits have not been read yet. */
  unread: string | null
  /** On the base here, not on origin's. */
  unpushed: boolean
}

export interface StationGraph {
  rows: GraphRow[]
  /** The most lanes any row has. */
  lanes: number
  /** The row that shows a commit, also one folded into a merge or hidden; -1 while it is not read. */
  rowOf: (sha: string) => number
}

export const STATE_COLORS: Record<StationFlowState, string> = {
  conflict: 'var(--fg2-status-danger-fg)',
  failed: 'var(--fg2-status-danger-fg)',
  merging: 'var(--fg2-yellow)',
  waiting: 'var(--fg2-status-success-fg)',
  working: 'var(--fg2-muted)',
  merged: 'var(--fg2-status-success-fg)',
}

export const flowNumber = (flow: StationFlow): string => (flow.flowNo === null ? '' : `F${flow.flowNo}`)
export const flowTitle = (flow: StationFlow): string => `${flowNumber(flow)} ${flow.title}`.trim() || flow.groupId

/** What a commit on the base's line is called: its Flow, the branch it merged, or its own title. */
export function commitTitle(history: StationHistory, commit: StationCommit, merged: (name: string) => string): string {
  const flow = commit.kind === 'flow_merge' ? history.flows.find((item) => item.groupId === commit.groupId) : undefined
  const branch = /^Merge (?:remote-tracking )?branch '(.+?)'(?: |$)/.exec(commit.subject)?.[1]
  return flow ? flowTitle(flow) : commit.kind === 'branch_merge' && branch ? merged(branch) : commit.subject
}

/** `12-24 15:20`, in the viewer's own time zone. */
export function shortTime(value: string | null): string {
  const date = new Date(value ?? '')
  if (Number.isNaN(date.getTime())) return ''
  const two = (part: number): string => String(part).padStart(2, '0')
  return `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`
}

export const flowOfRef = (history: StationHistory, ref: StationRef): StationFlow | null =>
  ref.kind === 'flow' ? history.flows.find((flow) => (ref.groupId ? flow.groupId === ref.groupId : flow.branch === ref.name)) ?? null : null

/** The commit a pick stands on, or null when the answer has no such place. */
export function pickedSha(history: StationHistory, pick: StationPick | null): string | null {
  if (!pick) return null
  if (pick.kind === 'commit') return pick.sha
  if (pick.kind === 'flow') return pick.sha ?? history.refs.find((ref) => flowOfRef(history, ref)?.groupId === pick.groupId)?.tip ?? null
  return history.refs.find((ref) => ref.name === pick.name && (ref.kind === 'remote') === pick.remote)?.tip ?? null
}

/** The read commits that `tip` reaches, itself included. */
export function reached(byId: ReadonlyMap<string, StationCommit>, tip: string | null): Set<string> {
  const seen = new Set<string>()
  const open = tip ? [tip] : []
  while (open.length) {
    const commit = byId.get(open.pop()!)
    if (!commit || seen.has(commit.sha)) continue
    seen.add(commit.sha)
    open.push(...commit.parents)
  }
  return seen
}

/** What a row leaves out so that its time stays in view. */
export interface RowFit {
  /** How many labels it draws; the rest are counted. */
  labels: number
  author: boolean
  /** Even without labels and author the title has next to no room: the row closes its gaps. */
  tight: boolean
}

/** Labels go first, then the author, then the title. `room` is what the other parts leave, `more` what the count of the left out labels takes. */
export function fitRow(room: number, author: number, labels: readonly number[], more: (shown: number) => number, titleGives: number): RowFit {
  for (let shown = labels.length; shown >= 0; shown -= 1) {
    if (labels.slice(0, shown).reduce((sum, label) => sum + label, 0) + more(shown) + author <= room) return { labels: shown, author: author > 0, tight: false }
  }
  return { labels: 0, author: false, tight: room + titleGives < more(0) }
}

export function buildGraph(history: StationHistory, mode: GraphMode, opened: ReadonlySet<string>): StationGraph {
  const { commits, base } = history
  const byId = new Map(commits.map((commit) => [commit.sha, commit]))
  const order = new Map(commits.map((commit, index) => [commit.sha, index]))
  const folds = mode === 'flow'

  const baseLine = new Set<string>()
  for (let sha = base.tip; sha && byId.has(sha) && !baseLine.has(sha); sha = byId.get(sha)!.parents[0] ?? null) baseLine.add(sha)

  /** The merge row a commit belongs to; null for one that stands on its own. */
  const mergeOf = (commit: StationCommit): string | null =>
    folds && commit.landedBy && baseLine.has(commit.landedBy) && !baseLine.has(commit.sha) ? commit.landedBy : null
  const isHidden = (commit: StationCommit): boolean => {
    if (!folds || baseLine.has(commit.sha)) return false
    const merge = mergeOf(commit)
    return commit.kind === 'internal_merge' || (merge !== null && !opened.has(merge))
  }

  // The parents each commit is drawn to. A hidden commit passes its own on, so a line runs on to the next shown ancestor.
  const drawn = new Map<string, string[]>()
  function reaches(from: string, target: string): boolean {
    const limit = order.get(target) ?? Infinity
    const seen = new Set<string>()
    const open = [...(drawn.get(from) ?? [])]
    while (open.length) {
      const sha = open.pop()!
      if (sha === target) return true
      if (seen.has(sha) || (order.get(sha) ?? Infinity) > limit) continue
      seen.add(sha)
      open.push(...(drawn.get(sha) ?? []))
    }
    return false
  }
  for (let i = commits.length - 1; i >= 0; i -= 1) {
    const commit = commits[i]
    const hidden = isHidden(commit)
    const folded = folds && baseLine.has(commit.sha) && !opened.has(commit.sha)
    const own = new Set<string>()
    const all: string[] = []
    for (const parent of folded ? commit.parents.slice(0, 1) : commit.parents) {
      const known = byId.get(parent)
      const through = known !== undefined && isHidden(known)
      if (!through && !hidden) own.add(parent)
      for (const sha of through ? drawn.get(parent) ?? [] : [parent]) if (!all.includes(sha)) all.push(sha)
    }
    // An ancestor found through hidden commits is left out when another line already leads to it.
    drawn.set(commit.sha, all.filter((sha) => own.has(sha) || !all.some((other) => other !== sha && reaches(other, sha))))
  }

  const shown = commits.filter((commit) => !isHidden(commit))
  const inside = new Map<string, StationCommit[]>()
  const holds = new Set<string>()
  for (const commit of commits) {
    const merge = mergeOf(commit)
    if (!merge || commit.kind === 'internal_merge') continue
    holds.add(merge)
    if (opened.has(merge)) inside.set(merge, [...(inside.get(merge) ?? []), commit])
  }

  // The commits of an opened merge follow its row, except one that a commit further down still has to come before.
  const waiting = new Map<string, number>()
  for (const commit of shown) for (const parent of drawn.get(commit.sha)!) waiting.set(parent, (waiting.get(parent) ?? 0) + 1)
  const listed: StationCommit[] = []
  const placed = new Set<string>()
  function place(commit: StationCommit): void {
    if (placed.has(commit.sha)) return
    placed.add(commit.sha)
    listed.push(commit)
    for (const parent of drawn.get(commit.sha)!) waiting.set(parent, waiting.get(parent)! - 1)
    for (const child of inside.get(commit.sha) ?? []) if (!waiting.get(child.sha)) place(child)
  }
  shown.forEach(place)

  const rowIndex = new Map(listed.map((commit, index) => [commit.sha, index]))
  function rowOf(sha: string): number {
    const commit = byId.get(sha)
    if (!commit) return -1
    const direct = rowIndex.get(sha)
    if (direct !== undefined) return direct
    const merge = mergeOf(commit)
    if (merge && !opened.has(merge)) return rowIndex.get(merge) ?? -1
    const near = (drawn.get(sha) ?? []).filter((parent) => rowIndex.has(parent))
    return rowIndex.get(near.find((parent) => !baseLine.has(parent)) ?? near[0] ?? '') ?? -1
  }

  const refsAt = new Map<number, StationRef[]>()
  const flowRow = new Map<string, number>()
  for (const ref of history.refs) {
    const at = rowOf(ref.tip)
    const flow = flowOfRef(history, ref)
    if (flow) flowRow.set(flow.groupId, at)
    if (at >= 0) refsAt.set(at, [...(refsAt.get(at) ?? []), ref])
  }

  const onBase = reached(byId, base.tip)
  const onRemote = reached(byId, base.remoteTip)
  const flows = new Map(history.flows.map((flow) => [flow.groupId, flow]))

  // Lane 0 is the base's from the start; it is drawn from the first row that touches it.
  const lanes: Array<string | null> = [base.tip]
  let baseDrawn = false
  const freeLane = (): number => {
    const free = lanes.findIndex((sha, lane) => lane > 0 && sha === null)
    return free < 0 ? Math.max(1, lanes.length) : free
  }
  let most = 1

  const rows = listed.map((commit, index): GraphRow => {
    const { sha } = commit
    const above = lanes.slice()
    const arriving = above.flatMap((waits, lane) => (waits === sha ? [lane] : []))
    const lane = arriving[0] ?? freeLane()
    const lines: GraphLine[] = []
    above.forEach((waits, from) => {
      if (waits === null || (from === 0 && !baseDrawn)) return
      if (waits === sha) lines.push({ part: 'in', from, to: lane, color: from })
      else lines.push({ part: 'pass', from, to: from, color: from })
    })
    for (const from of arriving) lanes[from] = null
    const [first, ...others] = drawn.get(sha)!
    lanes[lane] = first ?? null
    if (lane === 0) baseDrawn = true
    if (first) lines.push({ part: 'out', from: lane, to: lane, color: lane })
    for (const parent of others) {
      let to = lanes.findIndex((waits, at) => waits === parent && at !== lane)
      if (to < 0) {
        to = freeLane()
        lanes[to] = parent
      }
      if (to === 0) baseDrawn = true
      lines.push({ part: 'out', from: lane, to, color: to })
    }
    while (lanes.length > 1 && lanes[lanes.length - 1] === null) lanes.pop()
    const width = Math.max(lane, ...lines.map((line) => Math.max(line.from, line.to))) + 1
    most = Math.max(most, width)

    const flow = commit.kind === 'flow_merge' && commit.groupId ? flows.get(commit.groupId) ?? null : null
    // A Flow's present state belongs to the row its branch is on; a merge it has moved on from stays merged.
    const movedOn = flow !== null && flowRow.has(flow.groupId) && flowRow.get(flow.groupId) !== index
    const refs = refsAt.get(index) ?? []
    const names = new Set(refs.filter((ref) => ref.kind !== 'remote').map((ref) => ref.name))
    const isMerge = folds && baseLine.has(sha) && commit.parents.length > 1
    const unread = isMerge ? commit.parents.slice(1).find((parent) => !byId.has(parent)) ?? null : null
    const child = mergeOf(commit) !== null
    return {
      commit,
      lane,
      lines,
      width,
      flow,
      state: movedOn ? 'merged' : flow?.state ?? null,
      labels: refs.filter((ref) => ref.kind !== 'remote' || !names.has(ref.name)).map((ref) => {
        const own = flowOfRef(history, ref)
        return {
          name: ref.name,
          kind: ref.kind,
          text: ref.kind === 'remote' ? `origin/${ref.name}` : (own && flowNumber(own)) || ref.name,
          flow: own,
          state: own && own.groupId !== flow?.groupId ? own.state : null,
        }
      }),
      child,
      expandable: isMerge && (holds.has(sha) || unread !== null),
      expanded: isMerge && opened.has(sha),
      unread,
      unpushed: base.remoteTip !== null && !child && onBase.has(sha) && !onRemote.has(sha),
    }
  })
  return { rows, lanes: most, rowOf }
}
