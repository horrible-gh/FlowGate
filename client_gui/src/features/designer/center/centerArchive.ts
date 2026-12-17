// The Center session's Flow archive state: a Flow is read only until its archive read answered "not archived".
import { reactive } from 'vue'

export interface CenterArchiveDeps {
  /** Production archive read; missing/failed answers keep changes locked. */
  readonly readArchive?: (flowId: string) => Promise<{ archived: boolean }>
  projectId(flowId: string): string | null
  isDisposed(): boolean
  isOpen(projectId: string, flowId: string): boolean
}

export type CenterArchive = ReturnType<typeof createCenterArchive>

export function createCenterArchive(deps: CenterArchiveDeps) {
  const archiveStates = reactive<Record<string, boolean | null>>({})
  const archiveReads = new Map<string, number>()
  // A: the archive read in flight per Flow (settles when it answered or failed), and how long a
  // run command under way waits for it.
  const archiveWaits = new Map<string, Promise<void>>()
  const RUN_GATE_SETTLE_MS = 15_000
  let archiveSeq = 0

  function isFlowReadOnly(flowId: string): boolean {
    return deps.readArchive !== undefined && archiveStates[flowId] !== false
  }

  function isFlowArchived(flowId: string): boolean | null {
    const archived = archiveStates[flowId]
    return typeof archived === 'boolean' ? archived : null
  }

  function setFlowArchived(flowId: string, archived: boolean | null) {
    archiveReads.delete(flowId) // an event/change wins over an older in-flight read
    archiveStates[flowId] = archived
  }

  function refreshFlowArchive(flowId: string) {
    if (!deps.readArchive) return
    const pid = deps.projectId(flowId)
    const seq = ++archiveSeq
    archiveReads.set(flowId, seq)
    // A known answer stays while it is read again (no flicker); the server refuses writes to an archived Flow.
    if (typeof archiveStates[flowId] !== 'boolean') archiveStates[flowId] = null
    const current = () => !deps.isDisposed() && deps.projectId(flowId) === pid && archiveReads.get(flowId) === seq
    const answered: Promise<void> = Promise.resolve().then(() => deps.readArchive!(flowId)).then(
      (answer) => { if (current()) archiveStates[flowId] = typeof answer.archived === 'boolean' ? answer.archived : null },
      // Fail closed: the tab stays readable, its changes locked; the next refresh retries.
      () => { if (current()) archiveStates[flowId] = null },
    ).finally(() => { if (archiveWaits.get(flowId) === answered) archiveWaits.delete(flowId) })
    archiveWaits.set(flowId, answered)
  }

  /**
   * A: a run click under way (the run control's `settle`) that finds the archive state unanswered (not read yet, or
   * its read failed) waits for that answer instead of being dropped; a failed read is asked once more (the "next
   * refresh" its failure waits for). True: it waited, ask the gates again. False: nothing to wait for. No answer within
   * RUN_GATE_SETTLE_MS is the command's refusal
   * (`flow_archive_unconfirmed`, the run toast says it), never a silent end. A click on a Flow whose archive state is
   * unanswered before any command stays refused as before (archiveReadOnly.0152).
   */
  function settleRunGates(flowId: string): Promise<boolean> {
    const projectId = deps.projectId(flowId)
    if (deps.isDisposed() || !deps.readArchive || archiveStates[flowId] !== null || projectId === null || !deps.isOpen(projectId, flowId)) {
      return Promise.resolve(false)
    }
    if (!archiveWaits.has(flowId)) refreshFlowArchive(flowId)
    const answered = archiveWaits.get(flowId)
    if (!answered) return Promise.resolve(false)
    return new Promise<boolean>((resolve, reject) => {
      const timer = setTimeout(() => reject(Object.assign(new Error(''), { code: 'flow_archive_unconfirmed' })), RUN_GATE_SETTLE_MS)
      void answered.then(() => { clearTimeout(timer); resolve(true) })
    })
  }

  return {
    /** The archive state per Flow (null: being read / not known). */
    states: archiveStates as Readonly<Record<string, boolean | null>>,
    /** The archive read in flight per Flow. */
    waits: archiveWaits as ReadonlyMap<string, Promise<void>>,
    isFlowReadOnly,
    isFlowArchived,
    setFlowArchived,
    refreshFlowArchive,
    settleRunGates,
    forget: (flowId: string) => { archiveReads.delete(flowId) },
    clearReads: () => { archiveReads.clear() },
  }
}
