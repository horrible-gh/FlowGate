// (NR the earlier change, Q #510 E-1) — the Designer screen of this browser
// tab, kept so an F5 brings it back: the current Project, its Explorer Group context (the selected row and
// the open Groups), the Flow tabs in order, the active Flow and the left / right panel tabs. Same boundary rule
// as currentProjectStorage.ts / recentStorage.ts: no other module reads or writes this key.
//
// F148-6: kept in this browser tab's sessionStorage (an F5) and under the same key in localStorage, without the run
// result watches (a new tab or a browser restart; written only when this tab's screen changed, so it is the tab changed last). The key follows the per-user rule `flowgate.user.<username>.…` (conversation/drafts.ts, core/auth/logout.ts),
// so a logout clears it with the user's other keys. A stored value of another schema or one that does not
// parse is read as nothing. Best effort: a storage failure never blocks the screen.

export const DESIGNER_SESSION_VERSION = 2

export interface DesignerSessionSelection {
  kind: 'project' | 'group' | 'flow'
  id: string
}

export interface DesignerSessionExplorer {
  selection: DesignerSessionSelection | null
  /** The open Groups only (a closed Group is absent). */
  expandedGroupIds: string[]
}

export interface DesignerSessionTab {
  projectId: string
  flowId: string
  name: string
  groupId: string | null
}

export interface DesignerSessionSnapshot {
  v: typeof DESIGNER_SESSION_VERSION
  /** The active tab's Project; `explorer` is its Group context. */
  projectId: string
  /** F148-6: the open Projects in order, each with its open Groups. */
  projects: DesignerSessionProject[]
  explorer: DesignerSessionExplorer
  tabs: DesignerSessionTab[]
  activeFlowId: string | null
  leftMode: string
  rightTool: string
  /**
   * Saved items an F5 restore has not confirmed yet (its tree read failed or is slow) and the user has not changed
   * meanwhile; the next restore takes them over the fields above. An absent active Flow / panel tab is the user's.
   */
  pending?: DesignerSessionPending
  /**
   * the run result watches of the open Flows (runResultWatch `persisted`) and the results already
   * shown in each, so an F5 watches the same command again and never shows a shown result again. Absent when none; an
   * entry that does not read is left out alone (the rest of the snapshot stays).
   */
  runWatches?: DesignerSessionRunWatch[]
  runSeen?: DesignerSessionRunSeen[]
}

export interface DesignerSessionProject {
  projectId: string
  expandedGroupIds: string[]
}

/** one watched command — its Flow, run, start sequence once known and the run's event before it. */
export interface DesignerSessionRunWatch {
  flowId: string
  runId: string | null
  commandSeq: number | null
  afterSeq: number
}

/** the results shown in a Flow (`runId`, `commandSeq`, `endSeq` keys), the latest few. */
export interface DesignerSessionRunSeen {
  flowId: string
  keys: string[]
}

export interface DesignerSessionPending {
  tabs: DesignerSessionTab[]
  explorer: DesignerSessionExplorer
  activeFlowId?: string | null
  leftMode?: string
  rightTool?: string
}

export function designerSessionKey(username: string): string {
  return `flowgate.user.${username}.designer.session`
}

const isText = (value: unknown): value is string => typeof value === 'string' && value.length > 0
const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)

function toSelection(value: unknown): DesignerSessionSelection | null | undefined {
  if (value === null) return null
  if (!isRecord(value) || !isText(value.id)) return undefined
  return value.kind === 'project' || value.kind === 'group' || value.kind === 'flow' ? { kind: value.kind, id: value.id } : undefined
}

function toExplorer(value: unknown): DesignerSessionExplorer | undefined {
  if (!isRecord(value) || !Array.isArray(value.expandedGroupIds) || !value.expandedGroupIds.every(isText)) return undefined
  const selection = toSelection(value.selection)
  return selection === undefined ? undefined : { selection, expandedGroupIds: [...value.expandedGroupIds] }
}

function toTabs(value: unknown): DesignerSessionTab[] | undefined {
  if (!Array.isArray(value)) return undefined
  const tabs: DesignerSessionTab[] = []
  for (const tab of value) {
    if (!isRecord(tab) || !isText(tab.projectId) || !isText(tab.flowId) || typeof tab.name !== 'string') return undefined
    if (tab.groupId !== null && !isText(tab.groupId)) return undefined
    tabs.push({ projectId: tab.projectId, flowId: tab.flowId, name: tab.name, groupId: tab.groupId })
  }
  return tabs
}

function toProjects(value: unknown): DesignerSessionProject[] | undefined {
  if (!Array.isArray(value)) return undefined
  const projects: DesignerSessionProject[] = []
  for (const entry of value) {
    if (!isRecord(entry) || !isText(entry.projectId)) return undefined
    if (!Array.isArray(entry.expandedGroupIds) || !entry.expandedGroupIds.every(isText)) return undefined
    projects.push({ projectId: entry.projectId, expandedGroupIds: [...entry.expandedGroupIds] })
  }
  return projects
}

/** The stored snapshot of the current schema, or null (none, another schema, unreadable). Pure apart from the read. */
export function parseDesignerSession(raw: string | null): DesignerSessionSnapshot | null {
  if (!raw) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (!isRecord(value) || value.v !== DESIGNER_SESSION_VERSION || !isText(value.projectId)) return null
  const explorer = toExplorer(value.explorer)
  const tabs = toTabs(value.tabs)
  const projects = toProjects(value.projects)
  if (!explorer || !tabs || !projects || !isText(value.leftMode) || !isText(value.rightTool)) return null
  if (value.activeFlowId !== null && !isText(value.activeFlowId)) return null
  const snapshot: DesignerSessionSnapshot = {
    v: DESIGNER_SESSION_VERSION,
    projectId: value.projectId,
    projects,
    explorer,
    tabs,
    activeFlowId: value.activeFlowId,
    leftMode: value.leftMode,
    rightTool: value.rightTool,
  }
  if (value.pending !== undefined) {
    const pending = toPending(value.pending)
    if (!pending) return null
    snapshot.pending = pending
  }
  const runWatches = toRunWatches(value.runWatches)
  if (runWatches.length > 0) snapshot.runWatches = runWatches
  const runSeen = toRunSeen(value.runSeen)
  if (runSeen.length > 0) snapshot.runSeen = runSeen
  return snapshot
}

const isWholeOrNull = (value: unknown): value is number | null =>
  value === null || (typeof value === 'number' && Number.isInteger(value) && value >= 0)

/** the watches that read; one that does not is left out alone. */
function toRunWatches(value: unknown): DesignerSessionRunWatch[] {
  if (!Array.isArray(value)) return []
  const watches: DesignerSessionRunWatch[] = []
  for (const entry of value) {
    if (!isRecord(entry) || !isText(entry.flowId) || (entry.runId !== null && !isText(entry.runId))) continue
    if (!isWholeOrNull(entry.commandSeq) || !isWholeOrNull(entry.afterSeq) || entry.afterSeq === null) continue
    if (entry.commandSeq !== null && entry.runId === null) continue
    watches.push({ flowId: entry.flowId, runId: entry.runId, commandSeq: entry.commandSeq, afterSeq: entry.afterSeq })
  }
  return watches
}

/** the shown results that read; one that does not is left out alone. */
function toRunSeen(value: unknown): DesignerSessionRunSeen[] {
  if (!Array.isArray(value)) return []
  const seen: DesignerSessionRunSeen[] = []
  for (const entry of value) {
    if (!isRecord(entry) || !isText(entry.flowId) || !Array.isArray(entry.keys)) continue
    const keys = entry.keys.filter(isText)
    if (keys.length > 0) seen.push({ flowId: entry.flowId, keys })
  }
  return seen
}

function toPending(value: unknown): DesignerSessionPending | undefined {
  if (!isRecord(value)) return undefined
  const tabs = toTabs(value.tabs)
  const explorer = toExplorer(value.explorer)
  if (!tabs || !explorer) return undefined
  const pending: DesignerSessionPending = { tabs, explorer }
  if (value.activeFlowId !== undefined) {
    if (value.activeFlowId !== null && !isText(value.activeFlowId)) return undefined
    pending.activeFlowId = value.activeFlowId
  }
  for (const panel of ['leftMode', 'rightTool'] as const) {
    if (value[panel] === undefined) continue
    const mode = value[panel]
    if (!isText(mode)) return undefined
    pending[panel] = mode
  }
  return pending
}

export interface DesignerSessionRead {
  snapshot: DesignerSessionSnapshot
  /** F148-6: read from localStorage (this browser tab had none). */
  local: boolean
}

function readFrom(storage: () => Storage, username: string): DesignerSessionSnapshot | null {
  try {
    return parseDesignerSession(storage().getItem(designerSessionKey(username)))
  } catch {
    return null
  }
}

export function readDesignerSession(username: string): DesignerSessionRead | null {
  const own = readFrom(() => sessionStorage, username)
  if (own) return { snapshot: own, local: false }
  const shared = readFrom(() => localStorage, username)
  return shared ? { snapshot: shared, local: true } : null
}

/** This browser tab's snapshot (sessionStorage); with `shared`, localStorage too. */
export function writeDesignerSession(username: string, snapshot: DesignerSessionSnapshot, shared = true): void {
  try {
    sessionStorage.setItem(designerSessionKey(username), JSON.stringify(snapshot))
  } catch {
    /* best effort */
  }
  if (shared) writeSharedDesignerSession(username, snapshot)
}

/** F148-6: the localStorage snapshot only. */
export function writeSharedDesignerSession(username: string, snapshot: DesignerSessionSnapshot): void {
  const shared: DesignerSessionSnapshot = { ...snapshot }
  delete shared.runWatches
  delete shared.runSeen
  try {
    localStorage.setItem(designerSessionKey(username), JSON.stringify(shared))
  } catch {
    /* best effort */
  }
}

export function clearDesignerSession(username: string): void {
  for (const storage of [() => sessionStorage, () => localStorage]) {
    try {
      storage().removeItem(designerSessionKey(username))
    } catch {
      /* best effort */
    }
  }
}
