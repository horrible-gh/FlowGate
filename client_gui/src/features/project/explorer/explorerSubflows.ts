// The subflow rows under a Flow in the Project Explorer. The list is the group tree's (`subflows`); the Flow the Designer
// has open tells its own first (its Graph follows every run event), so a card finished inside shows here at once. An
// inner Canvas does not count its cards again while it is edited, so a tree read after that is newer than its row. The
// other Flows are read again with the tree on a run event or a Canvas change, once per burst.
import { onScopeDispose, ref, watch } from 'vue'
import { CANVAS_CLIENT_ID } from '@shared/canvasClient'
import { useProjectStore, type FlowSubflowSummary, type GroupTreeNode, type ProjectEventFrame } from '@/features/project'
import type { ExplorerOpenSubflows, ExplorerProject } from './projectExplorerTree'

/** A card's own event; it names the subflow (`subflow_key`) only when the card is inside one. */
const CARD_EVENT = 'graph_node_state_changed'
const RUN_EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'graph_run_status_changed', CARD_EVENT] as const
/** Cards moved in or out, a subflow placed or removed, renamed or discarded: all tell it by this one event. */
const CANVAS_EVENT = 'graph_canvas_changed'
/** The reasons of a Canvas change that can change a subflow row (a card's place, Hold or settings cannot). */
const ROW_REASONS: readonly unknown[] = ['draft', 'revision', 'title', 'discard']
const READ_DELAY_MS = 600

const numberOf = (ref: string | null): number => Number.parseInt(ref?.replace(/^#/, '') ?? '', 10) || Number.MAX_SAFE_INTEGER

/** Rows in card number order; a card without a number yet stays last. */
export function inCardOrder(rows: readonly FlowSubflowSummary[]): FlowSubflowSummary[] {
  return [...rows].sort((a, b) => numberOf(a.ref) - numberOf(b.ref))
}

/** `base` with the open Flow's own rows: all of them, or the one row replaced (added when `base` lacks it). */
export function mergeSubflows(base: readonly FlowSubflowSummary[], open: Pick<ExplorerOpenSubflows, 'rows' | 'complete'>): readonly FlowSubflowSummary[] {
  if (open.complete) return open.rows
  const fresh = new Map(open.rows.map((row) => [row.nodeKey, row]))
  const kept = base.map((row) => {
    const next = fresh.get(row.nodeKey)
    fresh.delete(row.nodeKey)
    return next ? { ...next, ref: next.ref ?? row.ref } : row
  })
  return [...kept, ...fresh.values()]
}

export function useExplorerSubflows(deps: {
  /** Subflow rows are shown at all (not in a picker without a Canvas). */
  shown(): boolean
  open(): ExplorerOpenSubflows | null
  /** The roots that read their tree now. */
  live(): readonly string[]
  nodes(pid: string): readonly GroupTreeNode[]
  read(pid: string): void
}) {
  const store = useProjectStore()
  const told = ref<Record<string, Pick<ExplorerOpenSubflows, 'rows' | 'complete'>>>({})
  // An edit of the open Graph hands out the same rows again; only rows that changed are told.
  let last = ''
  watch(deps.open, (open) => {
    const now = JSON.stringify(open ?? null)
    if (now === last) return
    last = now
    if (!open) return
    const before = told.value[open.flowId]
    const next = before && !open.complete
      ? { rows: mergeSubflows(before.rows, open), complete: before.complete }
      : { rows: open.rows, complete: open.complete }
    told.value = { ...told.value, [open.flowId]: next }
  }, { immediate: true })

  /**
   * A tree just read is newer than all that was told before, except the rows the main Canvas of the open Flow shows
   * now, and the row of an open inner Canvas that the tree does not have yet.
   */
  function treeRead(): void {
    const open = deps.open()
    const rows = !open || open.complete ? open?.rows ?? [] : open.rows.filter((row) => !listed(open.flowId, row.nodeKey))
    told.value = open && (open.complete || rows.length > 0) ? { [open.flowId]: { rows, complete: open.complete } } : {}
  }
  const listed = (flowId: string, nodeKey: string) => deps.live().some((pid) =>
    deps.nodes(pid).some((node) => node.id === flowId && node.subflows?.some((row) => row.nodeKey === nodeKey)))

  /** The display tree with each Flow's subflow rows; a Flow without any stays as it is. */
  function apply(project: ExplorerProject): ExplorerProject {
    for (const group of project.groups) {
      for (const flow of group.flows) {
        const own = told.value[flow.id]
        const rows = !deps.shown() ? [] : own ? mergeSubflows(flow.subflows ?? [], own) : flow.subflows ?? []
        if (rows.length > 0) flow.subflows = inCardOrder(rows)
        else delete flow.subflows
      }
    }
    return project
  }

  const live = () => (deps.shown() ? deps.live() : [])
  const inTree = (pid: string, flowId: string) => deps.nodes(pid).some((node) => node.id === flowId && node.subflows?.length)
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  function readSoon(pid: string): void {
    if (timers.has(pid)) return
    timers.set(pid, setTimeout(() => {
      timers.delete(pid)
      deps.read(pid)
    }, READ_DELAY_MS))
  }
  function follow(pids: () => readonly string[], events: readonly string[], event: (pid: string, frame: ProjectEventFrame) => void): void {
    watch(() => pids().join('\n'), (key, _prev, onCleanup) => {
      const stops = (key ? key.split('\n') : []).map((pid) =>
        store.subscribeProjectEvents(pid, { events, event: (frame) => event(pid, frame) }))
      onCleanup(() => { for (const stop of stops) stop() })
    }, { immediate: true })
  }
  // Only a Project with a subflow in its tree follows the run events.
  follow(() => live().filter((pid) => deps.nodes(pid).some((node) => node.subflows?.length)), RUN_EVENTS, (pid, frame) => {
    if (frame.type === CARD_EVENT && !frame.payload.subflow_key) return
    if (frame.groupId === null || inTree(pid, frame.groupId)) readSoon(pid)
  })
  // The first subflow of a Flow arrives by a saved draft, so every Project follows the Canvas changes. This tab's own
  // draft of a Flow without a subflow reads nothing: the open Flow tells its first subflow itself.
  follow(live, [CANVAS_EVENT], (pid, frame) => {
    if (frame.groupId === null) return
    const { reason, origin_client_id: origin } = frame.payload
    const has = inTree(pid, frame.groupId) || !!told.value[frame.groupId]?.rows.length
    if (has ? ROW_REASONS.includes(reason) : reason === 'draft' && origin !== CANVAS_CLIENT_ID) readSoon(pid)
  })
  onScopeDispose(() => { for (const timer of timers.values()) clearTimeout(timer) })

  return { apply, treeRead }
}
