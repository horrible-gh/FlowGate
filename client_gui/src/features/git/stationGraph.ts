// The rows of the Git station graph: which commits show, what a folded row holds, and the lanes and lines beside them.
// Pure functions over the history answer; nothing here touches the screen.
import type { StationCommit, StationFlow, StationFlowState, StationHistory, StationRef, StationRefKind } from './stationWire'

/** `flow`: every merge into the base and every branch beside it is one row. `all`: every commit as it is. */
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
  /** The row the line belongs to, as in `GraphRow.owner`. */
  owner: string
}

export interface GraphLabel {
  name: string
  kind: StationRefKind
  text: string
  flow: StationFlow | null
  /** The Flow's state, only one that a label marks. */
  state: StationFlowState | null
  /** Origin's base, which stands elsewhere than the base here. */
  origin: boolean
}

export interface GraphRow {
  key: string
  commit: StationCommit
  lane: number
  lines: GraphLine[]
  /** Whose line the row is on: the commit of the row that began it, or '' for the base's. */
  owner: string
  /** The end of a branch that is not in the base, folded into this row. */
  open: boolean
  /** The Flow a folded row stands for, when the answer knows it. */
  flow: StationFlow | null
  /** The ordinary branch an open row stands for. */
  branch: StationRef | null
  /** Only on the open row of a Flow. */
  state: StationFlowState | null
  labels: GraphLabel[]
  /** A commit shown below its opened row. */
  child: boolean
  expandable: boolean
  expanded: boolean
  /** How many commits the row holds; null for none, or while they are not all read. */
  count: number | null
  /** A commit of this row that has not been read yet. */
  unread: string | null
  /** On the base here, not on origin's. */
  unpushed: boolean
  /** On origin's base, not on the one here. */
  unfetched: boolean
}

export interface StationGraph {
  rows: GraphRow[]
  /** The most lanes any row has. */
  lanes: number
  /** The row that shows a commit, also one folded into it; -1 while it is not read. */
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

/** The read commits of the base's own line, the newest first. */
export function baseLine({ base, commits }: StationHistory): StationCommit[] {
  const byId = new Map(commits.map((commit) => [commit.sha, commit]))
  const line = new Set<StationCommit>()
  for (let commit = byId.get(base.tip ?? ''); commit && !line.has(commit); commit = byId.get(commit.parents[0] ?? '')) line.add(commit)
  return [...line]
}

/** What pressing a row picks. */
export function rowPick({ commit: { sha }, flow, branch, open }: GraphRow): StationPick {
  if (flow) return open ? { kind: 'flow', groupId: flow.groupId } : { kind: 'flow', groupId: flow.groupId, sha }
  return branch ? { kind: 'branch', name: branch.name, remote: branch.kind === 'remote' } : { kind: 'commit', sha }
}

/** The widest and the narrowest a label gets. */
export const LABEL_MOST = 156
export const LABEL_LEAST = 46
/** Between the parts after the title: normally, and once a row has nothing else left to give. */
export const PART_GAP = { full: 8, close: 5 }
/** The least a title keeps: normally, without the count of commits, and beside the mark of a merge or without the time. */
const TITLE_LEAST = { full: 104, uncounted: 90, short: 60 }
/** The least that the mark of a merge and the count of the labels left out keep. */
const MARK_LEAST = 26
const MORE_LEAST = 24
const LANE = 15
const LANE_LEAST = 6

/** The px between two lanes: narrower once the lanes would take more than a fifth of the graph. `width` is 0 until it is measured. */
export function laneGap(width: number, lanes: number): number {
  const room = width / 5
  if (!width || lanes < 2 || lanes * LANE + 6 <= room) return LANE
  return Math.min(LANE, Math.max(LANE_LEAST, Math.floor(((room - 18) / (lanes - 1)) * 10) / 10))
}

/** What a row draws in the room it has. */
export interface RowFit {
  /** The labels show their whole names, not only the last part. */
  whole: boolean
  /** How many labels it draws; the rest are counted. */
  labels: number
  count: boolean
  /** The labels get narrower. */
  squeezed: boolean
  time: boolean
  /** The least width of the title. */
  title: number
  /** The gaps after the title and the right end are closer. */
  tight: boolean
  /** The most that the mark of a merge and the count of the labels left out get; null for their own widths. */
  mark: number | null
  more: number | null
  /** The most that the icons get where they lie over the end of the row; null where they have a place of their own. */
  acts: number | null
  /** The most that a label gets where the icons lie over the end of the row, so that it ends before them; else null. */
  label: number | null
}

/** The widths of a row's parts, without the gap before them; only `side` brings its own. */
export interface RowParts {
  /** What the parts that never give way leave. */
  room: number
  /** What those parts leave besides, once the gaps are closer. */
  closer: number
  title: number
  labels: readonly { whole: number; tail: number }[]
  /** The count of the labels left out when this many are drawn; 0 when none are. */
  more: (drawn: number) => number
  /** The right end with the time, with the count of commits or without. */
  side: (count: boolean) => number
  /** The icons, which are the right end without the time; 0 without any. */
  acts: number
  /** What the icons may lie over besides the count of the labels left out, with the closer gaps. */
  under: number
  /** The mark of a merge being set up; 0 without one. */
  mark: number
}

export const rowFit = (labels: number, marked: boolean): RowFit =>
  ({ whole: true, labels, count: !marked, squeezed: false, time: !marked, title: marked ? TITLE_LEAST.short : TITLE_LEAST.full, tight: false, mark: null, more: null, acts: null, label: null })

/** What the parts of `RowParts` still take when every one has given way, with the gaps before them. */
export function leastRow(labels: number, marked: boolean): number {
  const others = [...(labels ? [LABEL_LEAST] : []), ...(labels > 1 ? [MORE_LEAST] : []), ...(marked ? [MARK_LEAST] : [])]
  return others.reduce((sum, part) => sum + PART_GAP.close + part, TITLE_LEAST.short)
}

/**
 * The parts give way one after another until the row fits; the title keeps its least and one label always stays.
 * The icons have a place of their own, seen or not. Only where all that is not enough do they lie over the end of the
 * row, and never over a label.
 */
export function fitRow({ room, closer, title, labels, more, side, acts, under, mark }: RowParts): RowFit {
  const marked = mark > 0
  const fit = rowFit(labels.length, marked)
  /** Some parts, each with the gap before it. */
  const taken = (...parts: number[]): number =>
    parts.reduce((sum, part) => (part > 0 ? sum + (fit.tight ? PART_GAP.close : PART_GAP.full) + part : sum), 0)
  /** The px the row lacks up to its last label. */
  const lackBefore = (least = fit.title): number => {
    const names = labels.slice(0, fit.labels).map(({ whole, tail }) => (fit.squeezed ? LABEL_LEAST : fit.whole ? whole : tail))
    return least + taken(...names, fit.mark ?? mark) - room - (fit.tight ? closer : 0)
  }
  /** The px the row lacks. */
  const lack = (least?: number): number => {
    const rest = taken(fit.more ?? more(fit.labels))
    if (fit.acts !== null) return lackBefore(least) + Math.max(rest, taken(fit.acts) - under)
    return lackBefore(least) + rest + (fit.time ? side(fit.count) : taken(acts))
  }
  const over = (least?: number): boolean => lack(least) > 0
  function cutTexts(): void {
    if (marked && over()) fit.mark = Math.max(MARK_LEAST, mark - lack())
    if (more(fit.labels) && over()) fit.more = Math.max(MORE_LEAST, more(fit.labels) - lack())
  }
  if (labels.some(({ whole }) => whole > LABEL_MOST) || over(Math.max(fit.title, title))) fit.whole = false
  while (fit.labels > 1 && over()) fit.labels -= 1
  if (!marked && over()) {
    fit.count = false
    fit.title = TITLE_LEAST.uncounted
  }
  if (over()) fit.squeezed = true
  if (over()) fit.time = false
  if (over()) fit.title = TITLE_LEAST.short
  if (over()) fit.tight = true
  cutTexts()
  if (acts && over()) {
    fit.acts = Math.max(0, Math.min(acts, under - lackBefore() - PART_GAP.close))
    // The place that was kept for the icons goes back to the two texts.
    fit.mark = null
    fit.more = null
    cutTexts()
    fit.label = Math.min(...labels.slice(0, fit.labels).map(({ tail }) => tail), LABEL_LEAST + Math.max(0, -lack()))
  }
  return fit
}

/** A row before its lanes and labels are known. */
interface GraphNode {
  key: string
  commit: StationCommit
  /** The commits its lines lead to; one that is not read yet lies below the last row. */
  to: string[]
  /** The read commits it stands for, itself included. */
  holds: string[]
  open: boolean
  flow: StationFlow | null
  branch: StationRef | null
  child: boolean
  expandable: boolean
  expanded: boolean
  count: number | null
  unread: string | null
}

const single = (commit: StationCommit, to: string[], within = ''): GraphNode => ({
  key: within ? `${within}/${commit.sha}` : commit.sha, commit, to, holds: [commit.sha], open: false, flow: null, branch: null,
  child: within !== '', expandable: false, expanded: false, count: null, unread: null,
})

const isReal = (commit: StationCommit): boolean => commit.kind !== 'internal_merge'

/** The history with what the folded rows and the labels are made of. */
interface Reading {
  history: StationHistory
  byId: ReadonlyMap<string, StationCommit>
  /** The base's own line, the newest commit first, with the place of each. */
  line: ReadonlyMap<string, number>
  /** The merge on that line a commit came in with; null for one on the line, or not in the base. */
  mergeOf: (commit: StationCommit) => string | null
  inBase: (sha: string) => boolean
}

function readingOf(history: StationHistory): Reading {
  const byId = new Map(history.commits.map((commit) => [commit.sha, commit]))
  const line = new Map<string, number>()
  for (let sha = history.base.tip; sha && byId.has(sha) && !line.has(sha); sha = byId.get(sha)!.parents[0] ?? null) line.set(sha, line.size)
  const mergeOf = ({ sha, landedBy }: StationCommit): string | null => (landedBy && line.has(landedBy) && !line.has(sha) ? landedBy : null)
  const inBase = (sha: string): boolean => line.has(sha) || (byId.has(sha) && mergeOf(byId.get(sha)!) !== null)
  return { history, byId, line, mergeOf, inBase }
}

const isOrigin = (history: StationHistory, ref: StationRef): boolean => ref.kind === 'remote' && ref.name === history.base.branch

/** The refs that get a label. A branch that is here and on origin has one, unless origin's has commits the one here lacks. */
function labelledRefs({ history, byId, inBase }: Reading): StationRef[] {
  const here = new Map(history.refs.filter((ref) => ref.kind !== 'remote').map((ref) => [ref.name, ref]))
  const shown = history.refs.filter((ref) => {
    const own = here.get(ref.name)
    if (ref.kind !== 'remote' || !own) return true
    if (own.tip === ref.tip) return false
    return isOrigin(history, ref) || (byId.has(ref.tip) && !inBase(ref.tip) && !reached(byId, own.tip).has(ref.tip))
  })
  return [...shown.filter((ref) => !isOrigin(history, ref)), ...shown.filter((ref) => isOrigin(history, ref))]
}

/** One row for each commit of the base's line and for each branch end beside it, with the commits of the opened ones below them. */
function foldedNodes({ history, byId, line, mergeOf, inBase }: Reading, refs: readonly StationRef[], opened: ReadonlySet<string>): GraphNode[] {
  const { commits, base } = history
  const order = new Map(commits.map((commit, index) => [commit.sha, index]))
  const placeOf = (sha: string): number => line.get(sha) ?? Infinity

  // Where a commit's line meets the base: the newest commit of the base's line it reaches, or one that is still to be read.
  const meets = new Map<string, string>()
  for (let i = commits.length - 1; i >= 0; i -= 1) {
    const { sha, parents } = commits[i]
    const found = line.has(sha) ? [sha] : parents.flatMap((parent) => (byId.has(parent) ? meets.get(parent) ?? [] : parent))
    if (found.length) meets.set(sha, found.reduce((best, other) => (placeOf(other) < placeOf(best) ? other : best)))
  }

  // Parents that are not read yet but known to be in the base, with the oldest place of its line that reaches them.
  const awaited = new Map<string, number>()
  if (base.tip && !byId.has(base.tip)) awaited.set(base.tip, Infinity)
  const inside = new Map<string, StationCommit[]>()
  for (const commit of commits) {
    const merge = mergeOf(commit)
    if (merge) {
      if (!inside.has(merge)) inside.set(merge, [])
      inside.get(merge)!.push(commit)
    }
    const place = placeOf(merge ?? commit.sha)
    if (place === Infinity) continue
    commit.parents.forEach((parent, at) => {
      if (!byId.has(parent)) awaited.set(parent, Math.max(awaited.get(parent) ?? 0, !merge && at === 0 ? Infinity : place))
    })
  }
  const missing = new Map([...awaited].map(([sha, place]) => [place, sha]))

  const groups: GraphNode[][] = []
  /** `closed`: its lines while folded; `kept`: those of them an opened row keeps; `ends`: where its last commit leads. */
  function add(row: Pick<GraphNode, 'commit' | 'open' | 'flow' | 'branch'>, held: StationCommit[], awaiting: string | null, lines: { closed: string[]; kept: string[]; ends: (last: string) => string[] }): void {
    const { sha } = row.commit
    const unread = history.nextCursor ? awaiting : null
    const inner = held.filter((commit) => isReal(commit) && commit.sha !== sha)
    const expandable = inner.length > 0 || unread !== null
    const expanded = expandable && opened.has(sha)
    const below = inner[0]?.sha ?? unread
    groups.push([
      {
        ...single(row.commit, expanded && below ? [...lines.kept, below] : lines.closed), ...row, expandable, expanded, unread,
        holds: [sha, ...held.map((commit) => commit.sha)],
        count: unread === null ? held.filter(isReal).length || null : null,
      },
      ...(expanded ? inner : []).map((commit, at) => single(commit, inner[at + 1] ? [inner[at + 1].sha] : unread ? [unread] : lines.ends(commit.sha), sha)),
    ])
  }

  for (const [sha, place] of line) {
    const commit = byId.get(sha)!
    const flow = commit.kind === 'flow_merge' ? history.flows.find((item) => item.groupId === commit.groupId) ?? null : null
    const kept = commit.parents.slice(0, 1)
    add({ commit, open: false, flow, branch: null }, inside.get(sha) ?? [], missing.get(place) ?? null, { closed: kept, kept, ends: (last) => [meets.get(last) ?? []].flat() })
  }

  const beside = (tip: string): Set<string> => {
    const seen = new Set<string>()
    const next = [tip]
    while (next.length) {
      const sha = next.pop()!
      if (seen.has(sha) || !byId.has(sha) || inBase(sha)) continue
      seen.add(sha)
      next.push(...byId.get(sha)!.parents)
    }
    return seen
  }
  const reach = new Map(refs.filter((ref) => byId.has(ref.tip) && !inBase(ref.tip)).map((ref) => [ref.tip, beside(ref.tip)]))
  for (const [tip, all] of reach) {
    // The branch ends this one stands on keep their own commits; the nearest ones get a line.
    const under = [...reach.keys()].filter((other) => other !== tip && all.has(other))
    const near = under.filter((other) => !under.some((upper) => upper !== other && reach.get(upper)!.has(other)))
    const held = [...all].filter((sha) => !near.some((other) => reach.get(other)!.has(sha)))
      .sort((a, b) => order.get(a)! - order.get(b)!).map((sha) => byId.get(sha)!)
    const awaiting = held.flatMap((commit) => commit.parents).find((parent) => !byId.has(parent) && !awaited.has(parent)) ?? null
    const here = refs.filter((ref) => ref.tip === tip)
    const main = here.find((ref) => flowOfRef(history, ref)) ?? here[0]
    const flow = flowOfRef(history, main)
    const ends = [meets.get(tip) ?? [], near].flat()
    add({ commit: byId.get(tip)!, open: true, flow, branch: flow || isOrigin(history, main) ? null : main }, held, awaiting, { closed: ends, kept: [], ends: () => ends })
  }
  return groups.sort(([a], [b]) => order.get(a.commit.sha)! - order.get(b.commit.sha)!).flat()
}

/** The states a label marks. */
const MARKED: readonly (StationFlowState | null)[] = ['conflict', 'merging']

export function buildGraph(history: StationHistory, mode: GraphMode, opened: ReadonlySet<string>): StationGraph {
  const { base } = history
  const reading = readingOf(history)
  const refs = labelledRefs(reading)
  const nodes = mode === 'flow' ? foldedNodes(reading, refs, opened) : history.commits.map((commit) => single(commit, commit.parents))

  // An opened row comes before its commits, so each of them ends up at its own row.
  const rowAt = new Map(nodes.flatMap((node, index) => node.holds.map((sha): [string, number] => [sha, index])))
  const labels = nodes.map((): GraphLabel[] => [])
  for (const ref of refs) {
    const at = rowAt.get(ref.tip)
    if (at === undefined) continue
    const flow = flowOfRef(history, ref)
    // The open row of a Flow already has its name.
    if (flow && nodes[at].open && nodes[at].flow?.groupId === flow.groupId) continue
    const origin = isOrigin(history, ref)
    labels[at].push({
      name: ref.name, kind: ref.kind, flow, origin,
      text: origin ? 'origin' : (flow && flowNumber(flow)) || ref.name,
      state: flow && MARKED.includes(flow.state) ? flow.state : null,
    })
  }

  const onBase = reached(reading.byId, base.tip)
  const onRemote = reached(reading.byId, base.remoteTip)

  // Lane 0 is the base's from the start; it is drawn from the first row that touches it.
  const lanes: Array<string | null> = [base.tip]
  const owners = ['']
  let baseDrawn = false
  const freeLane = (): number => {
    const free = lanes.findIndex((sha, lane) => lane > 0 && sha === null)
    return free < 0 ? Math.max(1, lanes.length) : free
  }

  const rows = nodes.map(({ to: targets, holds: _, ...node }, index): GraphRow => {
    const { sha } = node.commit
    const arriving = lanes.flatMap((waits, lane) => (waits === sha ? [lane] : []))
    const lane = arriving[0] ?? freeLane()
    const lines: GraphLine[] = []
    lanes.forEach((waits, from) => {
      if (waits === null || (from === 0 && !baseDrawn)) return
      if (waits === sha) lines.push({ part: 'in', from, to: lane, color: from, owner: owners[from] })
      else lines.push({ part: 'pass', from, to: from, color: from, owner: owners[from] })
    })
    if (!arriving.length) owners[lane] = sha
    for (const from of arriving) lanes[from] = null
    const [first, ...others] = targets
    lanes[lane] = first ?? null
    if (lane === 0) baseDrawn = true
    if (first) lines.push({ part: 'out', from: lane, to: lane, color: lane, owner: owners[lane] })
    for (const parent of others) {
      let to = lanes.findIndex((waits, at) => waits === parent && at !== lane)
      if (to < 0) {
        to = freeLane()
        lanes[to] = parent
        owners[to] = sha
      }
      if (to === 0) baseDrawn = true
      lines.push({ part: 'out', from: lane, to, color: to, owner: owners[lane || to] })
    }
    return {
      ...node,
      lane,
      lines,
      owner: owners[lane],
      state: node.open ? node.flow?.state ?? null : null,
      labels: labels[index],
      unpushed: base.remoteTip !== null && !node.child && onBase.has(sha) && !onRemote.has(sha),
      unfetched: !node.child && onRemote.has(sha) && !onBase.has(sha),
    }
  })
  return { rows, lanes: lanes.length, rowOf: (sha) => rowAt.get(sha) ?? -1 }
}
