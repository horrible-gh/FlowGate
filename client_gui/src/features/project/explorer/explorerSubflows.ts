// The subflow rows under a Flow in the Project Explorer. The list is the group tree's (`subflows`); the Flow the Designer
// has open tells its own first (its Graph follows every run event), so a card finished inside shows here at once. The
// other Flows are read again with the tree on a run event, once per burst.
import { onScopeDispose, ref, watch } from 'vue'
import { useProjectStore, type FlowSubflowSummary, type GroupTreeNode } from '@/features/project'
import type { ExplorerOpenSubflows, ExplorerProject } from './projectExplorerTree'

const RUN_EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'graph_run_status_changed'] as const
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
  watch(deps.open, (open) => {
    if (!open) return
    const before = told.value[open.flowId]
    const next = before && !open.complete
      ? { rows: mergeSubflows(before.rows, open), complete: before.complete }
      : { rows: open.rows, complete: open.complete }
    told.value = { ...told.value, [open.flowId]: next }
  }, { immediate: true })

  /** A tree just read is newer than what a Flow no longer open told. */
  function treeRead(): void {
    const openId = deps.open()?.flowId
    told.value = openId !== undefined && told.value[openId] ? { [openId]: told.value[openId] } : {}
  }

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

  // Only a Project with a subflow in its tree follows the run events.
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  const following = () => (deps.shown() ? deps.live() : []).filter((pid) => deps.nodes(pid).some((node) => node.subflows?.length))
  function readSoon(pid: string, flowId: string | null): void {
    if (flowId !== null && !deps.nodes(pid).some((node) => node.id === flowId && node.subflows?.length)) return
    if (timers.has(pid)) return
    timers.set(pid, setTimeout(() => {
      timers.delete(pid)
      deps.read(pid)
    }, READ_DELAY_MS))
  }
  watch(() => following().join('\n'), (key, _prev, onCleanup) => {
    const stops = (key ? key.split('\n') : []).map((pid) =>
      store.subscribeProjectEvents(pid, { events: RUN_EVENTS, event: (frame) => readSoon(pid, frame.groupId) }))
    onCleanup(() => { for (const stop of stops) stop() })
  }, { immediate: true })
  onScopeDispose(() => { for (const timer of timers.values()) clearTimeout(timer) })

  return { apply, treeRead }
}
