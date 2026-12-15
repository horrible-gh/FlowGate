// the open Flow's locks the mobile Conversation and attachment window need — the same two facts the PC Designer
// hands to them (DesignerShell: the attachment window's read-only / archive state, the Conversation's `sourceLocked`
// and `flowRunning`), read without the Designer's Center session so the Designer never loads on a phone.
//
// - Archive (read-only): GET /flows/{id}/archive (the store's readFlowArchive), read again on the project's
//   `group_view_refresh` and on a stream resync — the signal the Designer re-reads its archive state on. As on the PC
//   (designerCenterSession.isFlowReadOnly) a state not known yet (being read, or the read failed) locks; a re-read keeps
//   a known archive and turns anything else back to "not known" until it answers.
// - Run lock: GET /flows/{id}/runs/current (the store's loadFlowRun), read again on the run / gate events of that Flow
//   and on a resync. The rule is the PC's (center/run/flowRunLock.ts editLockOf + the archive override): archived →
//   `archived`; a run that is running / paused / stopping, or a gate whose Git work is going on → `run`; a run status not
//   confirmed (not read yet, or the read failed) → `unknown`; otherwise none. `sourceLocked` is any lock, `flowRunning`
//   the `run` lock only.
import { computed, getCurrentInstance, onBeforeUnmount, ref, watch, type ComputedRef } from 'vue'
import { useProjectStore, type FlowRun } from '@/features/project'

/** Run statuses that lock the Flow (server `editing.LOCKED`, the PC's RUN_LOCKED_STATUSES). */
const RUN_LOCKED_STATUSES: ReadonlySet<string> = new Set(['running', 'paused', 'stopping'])
/** The events after which the PC reads a Flow's run and gates again (useGateContext GATE_RUN_EVENTS). */
const RUN_EVENTS = ['graph_run_status_changed', 'graph_node_state_changed', 'gate_publish_job_changed', 'git_status_changed', 'git_pending_changed', 'git_finalize_done'] as const
/** The event after which the PC reads archive states again (DesignerShell, flowAttachments/operations.ts). */
const ARCHIVE_EVENT = 'group_view_refresh'

export interface MobileFlowTarget {
  readonly projectId: string
  readonly flowId: string
}

export type MobileFlowLock = 'archived' | 'run' | 'unknown' | null

export interface MobileFlowLocks {
  /** The attachment window's read-only rule (FlowAttachmentHost `isReadOnly`): locked unless the Flow is known not archived. */
  isReadOnly(flowId: string): boolean
  /** The attachment window's definite archive state (FlowAttachmentHost `isArchived`); null = not known yet. */
  isArchived(flowId: string): boolean | null
  readonly lock: ComputedRef<MobileFlowLock>
  /** The Conversation's `sourceLocked`: any lock of the open Flow. */
  readonly sourceLocked: ComputedRef<boolean>
  /** The Conversation's `flowRunning`: the open Flow's run lock only. */
  readonly flowRunning: ComputedRef<boolean>
  /** The open Flow's run status as last read; null = no run or not read. */
  readonly runStatus: ComputedRef<string | null>
  /**
   * Takes the open Flow's archive state from the answer of an archive / restore the server just accepted, at once and
   * without reading again; a read still under way is dropped so it cannot put back the state from before the change.
   */
  applyArchive(flowId: string, archived: boolean): void
}

export function useMobileFlowLocks(target: () => MobileFlowTarget | null): MobileFlowLocks {
  const projectStore = useProjectStore()
  const archived = ref<boolean | null>(null)
  const run = ref<FlowRun | null>(null)
  const runKnown = ref(false)
  let archiveSeq = 0
  let runSeq = 0
  let unsubscribe: (() => void) | null = null

  const isCurrent = (flowId: string) => target()?.flowId === flowId

  function readArchive(flowId: string): void {
    const seq = ++archiveSeq
    if (archived.value !== true) archived.value = null
    projectStore.readFlowArchive(flowId).then(
      (state) => { if (seq === archiveSeq && isCurrent(flowId)) archived.value = state.archived },
      () => { /* Stays locked as "not known"; the next event or resync reads again. */ },
    )
  }

  function readRun(flowId: string): void {
    const seq = ++runSeq
    projectStore.loadFlowRun(flowId).then(
      (answer) => {
        if (seq !== runSeq || !isCurrent(flowId)) return
        run.value = answer
        runKnown.value = true
      },
      () => { if (seq === runSeq && isCurrent(flowId)) runKnown.value = false },
    )
  }

  function stop(): void {
    unsubscribe?.()
    unsubscribe = null
    archiveSeq += 1
    runSeq += 1
  }

  watch(
    () => {
      const current = target()
      return current ? `${current.projectId}\u0000${current.flowId}` : ''
    },
    () => {
      stop()
      archived.value = null
      run.value = null
      runKnown.value = false
      const current = target()
      if (!current) return
      const { projectId, flowId } = current
      readArchive(flowId)
      readRun(flowId)
      unsubscribe = projectStore.subscribeProjectEvents(projectId, {
        events: [ARCHIVE_EVENT, ...RUN_EVENTS],
        event: (frame) => {
          if (!isCurrent(flowId)) return
          if (frame.type === ARCHIVE_EVENT) {
            readArchive(flowId)
            return
          }
          // A frame names its Flow by `flow_id` or its group id (flowCanvasEvents.ts); another Flow's frame is not ours.
          const named = frame.payload.flow_id ?? frame.groupId
          if (typeof named === 'string' && named && named !== flowId) return
          readRun(flowId)
        },
        resync: () => {
          if (!isCurrent(flowId)) return
          readArchive(flowId)
          readRun(flowId)
        },
      })
    },
    { immediate: true },
  )

  if (getCurrentInstance()) onBeforeUnmount(stop)

  const lock = computed<MobileFlowLock>(() => {
    if (!target()) return null
    if (archived.value !== false) return 'archived'
    const current = run.value
    if (current && (RUN_LOCKED_STATUSES.has(current.status) || current.nodeRuns?.some((node) => node.gate?.git_active === true))) return 'run'
    return runKnown.value ? null : 'unknown'
  })

  return {
    isReadOnly: (flowId) => !isCurrent(flowId) || archived.value !== false,
    isArchived: (flowId) => (isCurrent(flowId) ? archived.value : null),
    lock,
    sourceLocked: computed(() => lock.value !== null),
    flowRunning: computed(() => lock.value === 'run'),
    runStatus: computed(() => run.value?.status ?? null),
    applyArchive: (flowId, state) => {
      if (!isCurrent(flowId)) return
      archiveSeq += 1
      archived.value = state
    },
  }
}
