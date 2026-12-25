// the top band's run buttons on the server Graph run. Owned by the
// Center session, one state per open Flow; the Shell only sends the run commands here and shows what it reads back.
//
// one run per Flow (`running` | `paused` | `stopping` | `idle`) and one server call per
// button (R, 0002-CH turn 8 §2.3):
// - Next Step (`next`) / Run All (`all`): the step / full command (`startRun` with `step` / `full`). The server
//   starts a run of the latest revision or lets the Flow's idle run go on; a step opens the run candidates of the
//   moment and the run settles by itself — nothing is stopped from here afterwards. Only an idle Flow (or one with no
//   run) takes a command, and only then is the edited draft confirmed first (`prepare`).
// - Pause (`pause`): `/pause` (running -> paused). Resume (`resume`): `/resume`, the paused run's own command.
// - Stop (`stop`, `/stop`): the run is stopping at once and idle (stopped) once its AI processes ended.
// One action per Flow at a time (`action`); the buttons are off meanwhile, so nothing is queued behind it. After every
// answer the Flow's Canvas is read again (`refresh`): the cards' colour dots and the band are the server's. A refusal
// is kept as `error` (the server's code and message; the Shell turns it into a short toast) and the run is read again,
// so the buttons always show the server's run. No AI delegation engine here (0053 CH).
//
// a card's [승인] on the Canvas goes through here too: it approves
// the card of the Flow's run (read first when this tab does not know it), keeps the run it answers (the band's
// "Stopped · N next cards waiting" follows it) and reads the Canvas again. One approval per Flow at a time
// (`approving`, the card's key); it never touches `action`, so the run buttons stay as they are. A refusal is
// kept as `error` with kind `approval` (the Shell words it by cardStateView's grouping, with the server's own
// message) and the run is read again. What the refusal names in its params (the refused document, why, the
// documents approved before it) is kept with it (`refusal`), so the Shell's toast can say it too.
//
// a card's context menu goes through here too:
// - Set / release Hold (`hold`): the card setting `hold`, one per Flow at a time (`holding`, the card's key). It
//   never touches `action` and calls no run command: a released card is opened by the next step / full command only.
//   The answer's Hold is put on the run's node run of the card at once and told to the caller (`answered`), and only
//   then are the run and the Canvas read again, so those reads go out after the caller kept the answer. A refusal
//   (graph_run_locked, graph_hold_done_node, …) is kept as `error` with kind `hold`. An answer that comes after the
//   Flow's tab was closed (also when it was opened again since) or the project changed belongs to no open tab: it is
//   dropped — no Hold, no error, no read.
// - Revert (`timeMachine`): the Graph Time Machine of a done card on the Flow's run — the card and everything
//   below it. It is an action of the Flow (`action` `time_machine`: the run buttons are off meanwhile). Its outcome is
//   answered to the caller (the confirmation dialog shows the result, or the server's reasons when it is blocked), not
//   kept as `error`; the run it answers is kept and the Canvas is read again.
//
// whether the run status is confirmed (`readState`): a run read going on (`reading`) or
// failed (`failed`), and a Flow not read yet (`unread`), are not "no run": the Center session then keeps the run lock
// (its Canvas read's run status, or the run last known locked) and lets no command, edit or source mode change go until
// it is confirmed (`read`: a run read or a command's answer told it; `run` null = no run).
//
// an AI execution read while still requested turns running with no run event of its own (the
// AI start's frame may come before it): while the run read shows a running run with a requested execution, it is read
// again after REQUESTED_REREAD_MS, so the band's executions and a card's running lock (its WP window) follow it.
//
// one Run All / Next Step click confirms the drawn draft and starts the run. The confirmation
// re-reads the Canvas, and that re-read asks the archive state again (unknown until it answers) while this action keeps
// run reads out (`read` returns during an action). A gate asked meanwhile said no for "not answered yet", and the click
// ended after the confirmation with no run and no word (stg confirmed 16:28:17, run only on a
// second click at 16:29:13). Now an unanswered gate is waited for (`mayGo`: the run is read here, `settle` waits for the
// archive answer) and the same click goes on to `startRun`. Only a real no stops it: archived, a run started elsewhere,
// the tab closed, the AI setup cancelled.
import { cardApprovalFailureView, cardApprovalRefusalOf } from '../graph/cardStateView'
import type { FlowRunError, FlowRunInfo } from '../graph/flowGraphSource'
import { useCurrentUser } from '@/core/auth/currentUser'
import type { RunCommandLookup } from '@/features/project/flowRunApi'
import { createRunCommandStore, type CommandFence, type RunCommandScope, type RunCommandRecord } from './runCommandStore'
import { createRunCommandLock } from './runCommandLock'
import { dropCanvasCopies } from '../edit/pendingDraft'
import { isRunLocked } from './flowRunLock'
import { diagnosticId, safeErrorName, safeFlowLabel, recordRunFailureDiagnostic, runBlockageOf, type RunFailureDiagnostic } from './runFailureDiagnostic'
import { randomUuid } from '@shared/utils/uuid'
import type { FlowRunControl, FlowRunControlDeps, FlowRunFailure, FlowRunFailureContext, FlowRunFailureStage, FlowRunMode, FlowRunState, FlowTimeMachineOutcome } from './flowRunControlTypes'

export type { FlowRunAction, FlowRunControl, FlowRunControlDeps, FlowRunFailure, FlowRunFailureContext, FlowRunFailureStage, FlowRunMode, FlowRunReadState, FlowRunState, FlowTimeMachineOutcome } from './flowRunControlTypes'

/** how soon a run read showing a requested AI execution is read again. */
export const REQUESTED_REREAD_MS = 2000
/**
 * A: how many times one run click waits for an unanswered gate (run status, archive state) before
 * it takes the gate's no. Each wait is one answer the click would otherwise have dropped silently.
 */
export const RUN_GATE_SETTLE_ATTEMPTS = 3
/** The first background look at identities the server has not settled; doubles up to ORPHAN_RECHECK_MAX_MS. */
export const ORPHAN_RECHECK_MS = 15_000
export const ORPHAN_RECHECK_MAX_MS = 300_000
/** One start click goes on by itself while the server does not answer (a restart, a lost connection): up to this long. */
export const RUN_ANSWER_LIMIT_MS = 10 * 60_000
/** The wait before the next try; doubles up to RUN_RETRY_MAX_MS. */
export const RUN_RETRY_MS = 1_000
export const RUN_RETRY_MAX_MS = 10_000
/** A server error (rolled back, not a restart) is tried this many times in all, then told. */
export const RUN_SERVER_ERROR_TRIES = 3

export const createFlowRunState = (): FlowRunState => ({
  run: null,
  readState: 'unread',
  action: null,
  approving: null,
  holding: null,
  error: null,
})

/** the run with the card's node run (when it has one) held or released as answered. */
function withNodeHold(run: FlowRunInfo, nodeKey: string, hold: boolean): FlowRunInfo {
  if (!run.nodeRuns?.some((nodeRun) => nodeRun.nodeKey === nodeKey)) return run
  return { ...run, nodeRuns: run.nodeRuns.map((nodeRun) => (nodeRun.nodeKey === nodeKey ? { ...nodeRun, hold } : nodeRun)) }
}

/** a Graph Time Machine that did not run, as the dialog shows it. */
function timeMachineFailure(error: unknown): FlowTimeMachineOutcome {
  const refused = error as FlowRunError | null
  const code = typeof refused?.code === 'string' ? refused.code : null
  const message = error instanceof Error ? error.message.trim() : ''
  if (refused?.timeMachine) {
    return { kind: 'blocked', code, message, reasons: refused.timeMachine.reasons, impactNodeKeys: refused.timeMachine.impactNodeKeys }
  }
  return { kind: 'failed', code, status: typeof refused?.status === 'number' ? refused.status : null, message }
}

/** A refused request as the state keeps it (the server's code and status, its message as sent, its params' names). */
function failureOf(kind: FlowRunFailure['kind'], error: unknown, seq: number, context?: FlowRunFailureContext): FlowRunFailure {
  const refused = error as FlowRunError | null
  const code = typeof refused?.code === 'string' ? refused.code : null
  const status = typeof refused?.status === 'number' ? refused.status : null
  return {
    kind,
    code,
    status,
    // a refused draft save before ▶ keeps the server's words (the draft editor's errorMessage, safe to show).
    message: kind === 'run' && context?.stage !== 'save_draft' ? '' : error instanceof Error ? error.message : '',
    ...context,
    approval: kind === 'approval' ? cardApprovalFailureView(code, status, code === null && status === null) : null,
    refusal: kind === 'approval' ? cardApprovalRefusalOf(refused?.params) : null,
    blocked: kind === 'run' ? runBlockageOf(code, refused?.params) : null,
    seq,
  }
}

/**
 * 0156 T1 R2: a failure raised in this tab (TypeError, ReferenceError, a storage DOMException, ...) — no code, no HTTP
 * status, no response, not an HTTP client error. Before 0156 it reached the toast with no code and so with no reason.
 * The transport's own errors (FlowGraphApiError and the like) always carry a `status` field, null when no answer came.
 */
function isClientFailure(error: unknown): boolean {
  if (error === null || typeof error !== 'object') return true
  const e = error as { code?: unknown; status?: unknown; response?: unknown; isAxiosError?: unknown }
  return (typeof e.code !== 'string' || !e.code) && !('status' in e) && e.response === undefined && !e.isAxiosError
}

/** 0156 T1 R3: a thrown AI role check (A3 getMyAiRoles) becomes a run failure with its own code; the status stays. */
function aiSetupFailure(error: unknown): Error {
  const cause = error as { code?: unknown; status?: unknown } | null
  return Object.assign(new Error(''), { code: 'ai_setup_check_failed', causeCode: diagnosticId(cause?.code) },
    typeof cause?.status === 'number' ? { status: cause.status } : {})
}

/** No verdict from the server: nothing answered, or a proxy answered for a server that is away. */
function isUnanswered(error: unknown): boolean {
  const e = error as { code?: unknown; status?: unknown } | null
  if (!e || typeof e !== 'object' || !('status' in e)) return false
  return e.code === 'run_response_unreadable' || e.status === null || [408, 502, 503, 504].includes(e.status as number)
}

/** The server itself failed (and rolled back). */
function isServerError(error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status
  return typeof status === 'number' && status >= 500 && !isUnanswered(error)
}

/** The server said no. */
function isRefusal(error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status
  return typeof status === 'number' && status >= 400 && status < 500 && status !== 408
}

/** One run button's request while it is answered. */
interface RunRequest {
  stage: FlowRunFailureStage
  targetRunId: string | null
  readonly alive: () => boolean
  /** The sent identity (a start only). */
  pending: RunCommandRecord | undefined
  /** The server had taken an identity of this Flow: the click is that command. */
  taken: boolean
  /** The tries the server did not settle, and the last one's error. */
  misses: number
  lastMiss: unknown
  /** Waits for the next try after this error; false when it is final (a refusal, the time limit, a closed tab). */
  again(error: unknown): Promise<boolean>
  /** Repeats a step that is safe to repeat until the server settles it. */
  answered<T>(step: () => Promise<T>): Promise<T>
}

export function createFlowRunControl(deps: FlowRunControlDeps, runs: Record<string, FlowRunState>): FlowRunControl {
  const { source } = deps
  const currentUser = useCurrentUser()
  // 0156 T1 R4: lock order is injected store -> navigator.locks -> the cross-tab lease (runCommandLock: IndexedDB
  // compare-and-set, localStorage only where IndexedDB is missing). Any context without Web Locks gets the lease — the
  // insecure LAN origin and a secure browser lacking the API alike; tests inject a lock or drive the waits with fake timers.
  const commandStore = deps.commandStore ?? (source.lookupCommand
    ? createRunCommandStore({ makeRoom: dropCanvasCopies, ...(globalThis.navigator?.locks ? {} : { lock: createRunCommandLock() }) })
    : undefined)
  const username = deps.username ?? (() => currentUser.user.value?.username ?? null)
  const commandTimers = new Map<string, ReturnType<typeof setTimeout>>()
  const commandBackoff = new Map<string, number>()
  const now = () => commandStore?.now() ?? Date.now()
  const available = !!(source.loadRun && source.startRun && source.stopRun && source.resumeRun)
  // Latest read per Flow: an older read answering later is dropped, and an action outdates every read.
  const reads = new Map<string, number>()
  let seq = 0
  let failures = 0
  const scope = `run-control-${randomUuid()}`
  let requests = 0

  function diagnose(failure: FlowRunFailure) {
    const id = diagnosticId
    const record: RunFailureDiagnostic = Object.freeze({
      publicationId: id(failure.publicationId), scope: id(failure.scope), seq: failure.seq,
      localRequestId: id(failure.localRequestId), serverRequestId: id(failure.serverRequestId),
      action: id(failure.action), stage: id(failure.stage), mode: id(failure.mode),
      projectId: id(failure.projectId), flowId: id(failure.flowId), targetRunId: id(failure.targetRunId),
      baselineRunId: id(failure.baselineRunId), status: failure.status, code: id(failure.code), outcome: id(failure.outcome),
      blocked: failure.blocked ?? null,
      responseStatus: failure.responseStatus ?? failure.status, transport: failure.transport,
      commandRequestId: id(failure.commandRequestId), baseline: failure.baseline ? Object.freeze({ ...failure.baseline, runId: id(failure.baseline.runId), status: id(failure.baseline.status) }) : undefined,
      observation: failure.observation ? Object.freeze({state:failure.observation.state,runId:id(failure.observation.runId),status:id(failure.observation.status),lastEventSeq:failure.observation.lastEventSeq ?? null}) : null,
      ...(failure.errorName !== undefined ? { errorName: safeErrorName(failure.errorName) } : {}),
      ...(failure.causeCode !== undefined ? { causeCode: id(failure.causeCode) } : {}),
    })
    try { (deps.diagnose ?? recordRunFailureDiagnostic)(record) } catch { /* Diagnostics cannot break a command or its notice. */ }
  }

  function observed(state: FlowRunState, failure: FlowRunFailure | undefined, run: FlowRunInfo | null, failed = false) {
    if (!failure || state.error?.publicationId !== failure.publicationId) return
    state.error = { ...failure, observation: { state: failed ? 'failed' : 'read', runId: failed ? null : run?.runId ?? null, status: failed ? null : run?.status ?? null, lastEventSeq: failed ? null : run?.lastEventSeq ?? null } }
    diagnose(state.error)
  }
  // the next read of a Flow whose run read showed a requested execution.
  const rereads = new Map<string, ReturnType<typeof setTimeout>>()

  function dropReread(flowId: string) {
    const timer = rereads.get(flowId)
    if (timer !== undefined) clearTimeout(timer)
    rereads.delete(flowId)
  }

  function rereadWhileRequested(flowId: string, run: FlowRunInfo | null) {
    dropReread(flowId)
    if (run?.status !== 'running' || (run.requestedExecutionCount ?? 0) <= 0) return
    rereads.set(flowId, setTimeout(() => {
      rereads.delete(flowId)
      read(flowId)
    }, REQUESTED_REREAD_MS))
  }

  // Read back through `runs` (a reactive record): the object assigned is the raw one, its proxy is what changes show.
  const stateOf = (flowId: string): FlowRunState => {
    if (!runs[flowId]) runs[flowId] = createFlowRunState()
    return runs[flowId]
  }

  function commandScope(projectId: string, flowId: string): RunCommandScope {
    const user = username()
    if (!user) throw Object.assign(new Error(''), { code: 'run_user_unknown' })
    return { username: user, projectId, flowId }
  }
  function stopCommandTimer(flowId: string) {
    const timer = commandTimers.get(flowId)
    if (timer !== undefined) clearTimeout(timer)
    commandTimers.delete(flowId)
  }
  /** Drops a sent identity the server settled: taken, voided, refused at its first try, or its Flow is gone. */
  function forgetCommand(owner: RunCommandScope, cid: string) {
    commandStore!.clear(owner, cid)
    commandStore!.dropOrphan(owner, cid)
  }
  /** The server took this identity: the Shell arms the result of that very command. */
  function connectCommand(flowId: string, owner: RunCommandScope, cid: string, taken: Extract<RunCommandLookup, { kind: 'found' }>) {
    const state = stateOf(flowId)
    state.confirmedCommand = { commandRequestId: cid, runId: taken.runId, commandSeq: taken.commandSeq, replayed: true }
    if (state.error?.commandRequestId === cid) state.error = null
    forgetCommand(owner, cid)
  }
  /** Asks the server about one sent identity (`voiding`: voids it unless it was taken). No verdict rejects. */
  async function askCommand(projectId: string, flowId: string, cid: string, voiding = false): Promise<Exclude<RunCommandLookup, { kind: 'failed' }>> {
    const result = await (voiding ? source.voidCommand?.(projectId, flowId, cid) : source.lookupCommand?.(projectId, flowId, cid)) ?? { kind: 'legacy' as const }
    if (result.kind === 'failed') throw result.error ?? Object.assign(new Error(''), { code: null, status: null })
    return result
  }
  /** Looks the kept identities up again later, with no word on screen: 15 s, doubling to 5 min, until they are settled. */
  function lookLater(flowId: string) {
    stopCommandTimer(flowId)
    const delay = commandBackoff.get(flowId) ?? ORPHAN_RECHECK_MS
    commandBackoff.set(flowId, Math.min(ORPHAN_RECHECK_MAX_MS, delay * 2))
    commandTimers.set(flowId, setTimeout(() => {
      commandTimers.delete(flowId)
      void recoverPending(flowId)
    }, delay))
  }
  /** Every sent identity of the Flow that is not settled yet: the pending record's and the journal's. */
  function keptCommands(owner: RunCommandScope): string[] {
    const primary = commandStore!.read(owner)
    return [...new Set([...commandStore!.orphans(owner).map((orphan) => orphan.commandRequestId),
      ...(primary.kind === 'pending' ? [primary.record.commandRequestId] : [])])]
  }
  /**
   * The background look at what earlier clicks left: a taken command is connected, a settled one dropped. It never sends or
   * voids and shows nothing; what stays open is looked up again later and settled by the next click at the latest.
   */
  async function recoverPending(flowId: string): Promise<void> {
    const projectId = deps.projectId(flowId)
    const state = runs[flowId]
    if (!commandStore || !projectId || !state || !deps.isOpen(projectId, flowId)) return
    let owner: RunCommandScope
    try { owner = commandScope(projectId, flowId) } catch { return }
    if (!keptCommands(owner).length) return
    // A command of this tab is going: it settles them itself, and what it leaves is looked up after it.
    if (state.action) { lookLater(flowId); return }
    const alive = () => deps.projectId(flowId) === projectId && username() === owner.username && deps.isOpen(projectId, flowId) && runs[flowId] === state && !state.action
    try {
      await commandStore.withLock(owner, async () => {
        let open = false
        for (const cid of keptCommands(owner)) {
          if (!alive()) return
          const result = await askCommand(projectId, flowId, cid).catch(() => null)
          if (!alive()) return
          if (result?.kind === 'found') connectCommand(flowId, owner, cid, result)
          else if (result?.kind === 'voided' || result?.kind === 'flow_gone') forgetCommand(owner, cid)
          else open = true
        }
        if (open) lookLater(flowId)
        else { stopCommandTimer(flowId); commandBackoff.delete(flowId) }
      })
    } catch {
      // Another tab holds the Flow's command lease, or the lookup failed: look again later.
      if (runs[flowId] === state) lookLater(flowId)
    }
  }
  /**
   * What earlier clicks left never stops this one. An identity the server took is that command (true: this click is it);
   * any other is voided on the server, so it can never run later. Only an undelivered request of the same command is kept:
   * this click sends it, under its own identity. A record that cannot be read is dropped — the journal still names it.
   */
  async function settleEarlier(projectId: string, flowId: string, owner: RunCommandScope, mode: 'step' | 'full', subflow: string | undefined, request: RunRequest): Promise<boolean> {
    const primary = commandStore!.read(owner)
    if (primary.kind === 'corrupt') commandStore!.discardCorrupt(owner)
    const resend = primary.kind === 'pending' && commandStore!.isSameCommand(primary.record, mode, subflow) ? primary.record.commandRequestId : null
    let taken = false
    for (const cid of keptCommands(owner)) {
      const result = await request.answered(() => askCommand(projectId, flowId, cid, cid !== resend))
      if (!request.alive()) return false
      if (result.kind === 'found') {
        connectCommand(flowId, owner, cid, result)
        taken = true
      } else if (result.kind === 'voided' || result.kind === 'flow_gone') forgetCommand(owner, cid)
      // A server without the registry cannot void: the journal keeps the identity, the record makes way.
      else if (cid !== resend) commandStore!.clear(owner, cid)
    }
    return taken
  }
  /**
   * After the last try of a start failed: whether the server took the command after all. A refusal of the first try settles
   * its identity; a refusal of a later try says nothing about the earlier ones, so the identity is voided (or found taken).
   */
  async function settleFailedStart(projectId: string, flowId: string, record: RunCommandRecord, request: RunRequest, error: unknown): Promise<boolean> {
    const code = (error as { code?: unknown } | null)?.code
    const conflict = code === 'command_request_conflict'
    try {
      if (code === 'command_request_voided' || (isRefusal(error) && !conflict && record.attempts === 1)) {
        forgetCommand(record, record.commandRequestId)
        return false
      }
      commandStore!.retain(record)
      if (isRefusal(error)) {
        const result = await askCommand(projectId, flowId, record.commandRequestId, !conflict).catch(() => null)
        if (!request.alive()) return false
        if (result?.kind === 'found') {
          connectCommand(flowId, record, record.commandRequestId, result)
          return true
        }
        if (result?.kind === 'voided' || result?.kind === 'flow_gone') {
          forgetCommand(record, record.commandRequestId)
          return false
        }
      }
      lookLater(flowId)
    } catch { /* The failure itself is still told. */ }
    return false
  }

  function read(flowId: string, failure?: FlowRunFailure) {
    const projectId = deps.projectId(flowId)
    if (!available || projectId === null || runs[flowId]?.action) return
    const token = ++seq
    reads.set(flowId, token)
    stateOf(flowId).readState = 'reading'
    source.loadRun!(projectId, flowId).then(
      (run) => {
        if (reads.get(flowId) !== token || !deps.isOpen(projectId, flowId)) return
        reads.delete(flowId)
        const state = stateOf(flowId)
        if (state.action) return
        state.run = run
        state.readState = 'read'
        observed(state, failure, run)
        rereadWhileRequested(flowId, run)
        // A fresh opening (including sending at F5) only looks up; it never resends.
        if (!failure) void recoverPending(flowId)
      },
      () => {
        if (reads.get(flowId) !== token) return
        reads.delete(flowId)
        // Not "no run": the run stays unconfirmed (the session keeps its lock) until a later read answers.
        if (deps.isOpen(projectId, flowId) && runs[flowId]) {
          runs[flowId].readState = 'failed'
          observed(runs[flowId], failure, null, true)
        }
      },
    )
  }

  /** Tells the server how a start that met trouble ended; a click the server settled at once is not told. */
  function reportStart(id: string, projectId: string, flowId: string, mode: FlowRunMode, startedAt: number, request: RunRequest, ran: boolean, failure: FlowRunFailure | undefined) {
    if (!source.reportRunStart || (!failure && request.misses === 0)) return
    const last = (failure ?? request.lastMiss) as { code?: unknown; status?: unknown; serverRequestId?: unknown } | null
    try {
      source.reportRunStart({
        id, projectId, flowId, mode: mode === 'next' ? 'step' : 'full',
        commandRequestId: request.pending?.commandRequestId ?? null,
        stage: failure?.stage ?? request.stage,
        outcome: failure?.outcome ?? (ran ? 'recovered' : 'not_run'),
        status: typeof last?.status === 'number' ? last.status : null,
        code: diagnosticId(last?.code),
        misses: request.misses,
        elapsedMs: Math.max(0, now() - startedAt),
        occurredAt: new Date(startedAt).toISOString(),
        requestId: diagnosticId(last?.serverRequestId),
      })
    } catch { /* A report never breaks a command. */ }
  }

  /** The context belongs to this opening of this Flow; late answers cannot migrate to a reopened tab. */
  async function act(flowId: string, action: FlowRunMode | 'pause' | 'resume' | 'stop', body: (projectId: string, state: FlowRunState, request: RunRequest) => Promise<boolean>) {
    const projectId = deps.projectId(flowId)
    if (!available || projectId === null) return false
    const state = stateOf(flowId)
    if (state.action) return false
    const actingUsername = username()
    const alive = () => deps.projectId(flowId) === projectId && deps.isOpen(projectId, flowId) && runs[flowId] === state
      && (!commandStore || username() === actingUsername)
    const starting = action === 'next' || action === 'all'
    const localRequestId = `${scope}:request:${++requests}`
    const baselineRunId = state.run?.runId ?? null
    const baseline = { state: state.readState === 'read' ? (state.run ? 'run' as const : 'none' as const) : 'unread' as const,
      runId: state.run?.runId ?? null, status: state.run?.status ?? null, lastEventSeq: state.run?.lastEventSeq ?? null }
    const flowLabel = safeFlowLabel(deps.flowLabel?.(flowId))
    const startedAt = now()
    let waits = 0
    let serverErrors = 0
    const request: RunRequest = {
      stage: starting ? 'before_prepare' : 'target_read', targetRunId: null, alive, pending: undefined, taken: false, misses: 0, lastMiss: null,
      async again(error) {
        if (!isUnanswered(error) && !(isServerError(error) && ++serverErrors < RUN_SERVER_ERROR_TRIES)) return false
        request.misses += 1
        request.lastMiss = error
        if (now() - startedAt >= RUN_ANSWER_LIMIT_MS) return false
        await new Promise((done) => setTimeout(done, Math.min(RUN_RETRY_MAX_MS, RUN_RETRY_MS * 2 ** waits++)))
        return alive()
      },
      async answered(step) {
        for (;;) {
          try { return await step() } catch (error) { if (!(await request.again(error))) throw error }
        }
      },
    }
    state.action = action
    state.error = null
    reads.delete(flowId)
    let ok = false
    let failure: FlowRunFailure | undefined
    try {
      ok = await body(projectId, state, request)
    } catch (error) {
      if (alive() && request.pending && commandStore) request.taken = await settleFailedStart(projectId, flowId, request.pending, request, error)
      if (alive() && !request.taken) {
        const refused = error as FlowRunError | null
        const status = typeof refused?.status === 'number' ? refused.status : null
        const sent = request.stage === 'start' || request.stage === 'pause' || request.stage === 'resume' || request.stage === 'stop'
        // A code-less failure raised in this tab before anything was sent is `client_error` (failed), with its exception
        // name kept for diagnosis. After sending, no answer stays unconfirmed.
        const client = isClientFailure(error)
        const clientError = client && !sent
        const outcome = clientError ? 'failed'
          : refused?.code === 'run_response_unreadable' ? 'unconfirmed'
          : sent && (status === null || status >= 500 || status === 408) ? 'unconfirmed'
          : request.stage === 'revision' || (status !== null && status >= 400 && status < 500) ? 'rejected' : 'failed'
        const named = error as { name?: unknown; errorName?: unknown; causeCode?: unknown } | null
        const errorName = safeErrorName(named?.errorName) ?? (client ? safeErrorName(named?.name) : null)
        // The server stayed away for the whole wait: that is the reason to tell.
        const away = request.misses > 0 && isUnanswered(error) && !refused?.code
        const n = ++failures
        failure = failureOf('run', clientError ? { code: 'client_error' } : away ? { code: 'run_server_no_answer', status } : error, n, {
          scope, publicationId: `${scope}:failure:${n}`, localRequestId,
          serverRequestId: diagnosticId(refused?.serverRequestId),
          action: starting ? 'start' : action, mode: starting ? action : null,
          stage: request.stage, projectId, flowId, flowLabel, targetRunId: request.targetRunId,
          baselineRunId, baseline, outcome, observation: {state:'pending',runId:null,status:null,lastEventSeq:null},
          commandRequestId: request.pending?.commandRequestId ?? null, responseStatus: status,
          transport: refused?.code === 'run_response_unreadable' ? 'unreadable_2xx' : status === null ? 'no_response' : 'http_error',
          ...(errorName !== null ? { errorName } : {}),
          ...(typeof named?.causeCode === 'string' || named?.causeCode === null ? { causeCode: diagnosticId(named?.causeCode) } : {}),
        })
        state.error = failure
        diagnose(failure)
      }
    } finally {
      state.action = null
    }
    if (!alive()) return false
    if (action === 'next' || action === 'all') reportStart(localRequestId, projectId, flowId, action, startedAt, request, ok || request.taken, failure)
    if (!ok) read(flowId, failure)
    deps.refresh(flowId)
    return ok
  }

  /** The run this tab knows, else the server's current one (null: none). */
  async function runIdOf(projectId: string, flowId: string, state: FlowRunState): Promise<string | null> {
    return state.run?.runId ?? (await source.loadRun!(projectId, flowId))?.runId ?? null
  }

  function run(flowId: string, mode: FlowRunMode, subflow?: string): Promise<boolean> {
    const scope: [] | [string] = subflow ? [subflow] : []
    return act(flowId, mode, async (projectId, state, request) => {
      /**
       * gui.0002 A: whether the command may go on now. A gate with no answer yet is not a no: an unconfirmed run status is
       * read here (this action keeps `read` out, so nothing else would confirm it) and the session's `settle` waits for
       * the archive answer; then the gates are asked again. Only a no that stands after the answers stops the click.
       */
      const mayGo = async (): Promise<boolean> => {
        for (let attempt = 0; ; attempt++) {
          if (!deps.isOpen(projectId, flowId) || runs[flowId] !== state || isRunLocked(state.run)) return false
          if (deps.canProceed?.(flowId) !== false) return true
          if (attempt >= RUN_GATE_SETTLE_ATTEMPTS) return false
          let waited = false
          if (state.readState !== 'read') {
            const stage = request.stage
            request.stage = 'target_read'
            const current = await request.answered(() => source.loadRun!(projectId, flowId))
            if (!request.alive()) return false
            request.stage = stage
            state.run = current
            state.readState = 'read'
            waited = true
          }
          if (deps.settle && (await deps.settle(flowId))) waited = true
          if (!request.alive()) return false
          if (!waited) return false
        }
      }
      /**
       * A preparation step (the AI role check, the draft save) may fail because the server is away without saying so. The
       * run read tells: once it answers, the step is asked again — only one more time when its failure names no lost answer.
       */
      const prepared = async <T>(step: () => Promise<T>): Promise<T> => {
        for (let repeated = false; ; repeated = true) {
          try { return await step() } catch (error) {
            const unanswered = isUnanswered(error)
            if (isRefusal(error) || (repeated && !unanswered)) throw error
            if (unanswered && !(await request.again(error))) throw error
            try { await request.answered(() => source.loadRun!(projectId, flowId)) } catch { throw error }
            if (!request.alive()) throw error
          }
        }
      }
      /**
       * Sends the start until the server settles it. Each further try first asks whether the last one was taken after all,
       * then sends the same identity again: the server runs one identity once. Null: it was taken (connected here).
       */
      const send = async (owner: RunCommandScope, fence: CommandFence, requestedMode: 'step' | 'full'): Promise<FlowRunInfo | null> => {
        // The execution boundary: a holder that lost the cross-tab lease never sends. Nothing async between here and the POST.
        await fence()
        let record = commandStore!.sending(owner, requestedMode, ...scope)
        for (;;) {
          request.pending = record
          request.stage = 'start'
          try {
            return await source.startRun!(projectId, flowId, requestedMode, record.commandRequestId, ...scope)
          } catch (error) {
            if (!(await request.again(error))) throw error
            const known = await request.answered(() => askCommand(projectId, flowId, record.commandRequestId)).catch(() => null)
            if (!request.alive()) throw error
            if (known?.kind === 'found') {
              connectCommand(flowId, owner, record.commandRequestId, known)
              return null
            }
            if (known?.kind !== 'not_found') throw error
            await fence()
            record = commandStore!.resending(record)
          }
        }
      }
      const execute = async (owner: RunCommandScope | null, fence: CommandFence) => {
        if (!request.alive()) return false
        const requestedMode = mode === 'next' ? 'step' : 'full'
        if (commandStore && owner) {
          request.stage = 'command_lookup'
          request.taken = await settleEarlier(projectId, flowId, owner, requestedMode, subflow, request)
          // A taken command consumes this click, also when its run is running.
          if (request.taken || !request.alive()) return false
        }
        // A locked run takes no command (its buttons are Pause / Resume / Stop); the draft is confirmed on an idle Flow only.
        if (isRunLocked(state.run)) return false
        request.stage = 'before_prepare'
        if (deps.beforePrepare) {
          let ready: boolean
          // A failed AI role check is told as such (ai_setup_check_failed); a cancel (false) stays silent.
          try { ready = await prepared(() => deps.beforePrepare!(flowId, mode)) } catch (error) { throw aiSetupFailure(error) }
          if (!ready) return false
          // The AI setup modal can outlast the cross-tab lease (a backgrounded or frozen tab): still the holder?
          await fence()
        }
        if (!(await mayGo())) return false
        // gui.0002 A: pending draft saves settle before anything reads or confirms the candidate — also on a Flow with no
        // run yet — so a save's own Canvas re-read (it asks the archive state again) is answered before the confirmation.
        if (deps.hasDraftToConfirm?.(flowId) && deps.saveDraftBeforeCheck) {
          request.stage = 'save_draft'
          // a refused save rejects with its refusal and is told like a refused ▶ (stage save_draft).
          if (!(await prepared(() => deps.saveDraftBeforeCheck!(flowId)))) return false
          if (!(await mayGo())) return false
        }
        if (state.run?.status === 'idle' && source.checkRevisionAdoption) {
          // A negative assessment is a run refusal. Only failure to obtain an assessment falls back (T A-2.3).
          request.stage = 'revision'
          let refusal: FlowRunError | null = null
          try {
            refusal = await source.checkRevisionAdoption(projectId, flowId)
          } catch {
            // The command still enforces adoption; the revision notice explains a pinned view if it refuses.
          }
          if (!(await mayGo())) return false
          if (refusal) throw refusal
        }
        request.stage = 'prepare'
        if (!(await deps.prepare(flowId))) return false
        // gui.0002 A: the confirmation re-reads the Canvas (and so the archive state); its answer is waited for here, in
        // this click, instead of ending it with the draft confirmed and no run.
        if (!(await mayGo())) return false
        // One server call: the step / full command. Nothing is stopped from here after it (settles the step).
        if (!request.alive()) return false
        let answer: FlowRunInfo
        if (commandStore && owner) {
          const taken = await send(owner, fence, requestedMode)
          if (!request.alive()) return false
          if (taken === null) {
            request.taken = true
            return false
          }
          answer = taken
        } else {
          // No identity to send again safely: one try.
          request.stage = 'start'
          answer = await (subflow ? source.startRun!(projectId, flowId, requestedMode, undefined, subflow) : source.startRun!(projectId, flowId, requestedMode))
          if (!request.alive()) return false
        }
        state.run = answer
        state.readState = 'read'
        if (answer.command) state.confirmedCommand = answer.command
        if (request.pending && owner) {
          forgetCommand(owner, request.pending.commandRequestId)
          stopCommandTimer(flowId)
          commandBackoff.delete(flowId)
        }
        return true
      }
      if (!commandStore) return execute(null, async () => {})
      // 0156 T1 R2: the owner (username) is resolved once, as part of the command lookup — a missing user is a
      // command_lookup failure, not a before_prepare one. Same lock key and lookup order as before.
      request.stage = 'command_lookup'
      const owner = commandScope(projectId, flowId)
      return commandStore.withLock(owner, (fence) => execute(owner, fence))
    })
  }

  /** Pause / resume / stop of the Flow's run: one server call on the run this tab knows (or the current one). */
  function control(flowId: string, action: 'pause' | 'resume' | 'stop', call: (projectId: string, runId: string) => Promise<FlowRunInfo>) {
    return act(flowId, action, async (projectId, state, request) => {
      const runId = await runIdOf(projectId, flowId, state)
      if (!runId || !request.alive()) return false
      request.targetRunId = runId
      request.stage = action
      const answer = await call(projectId, runId)
      if (!request.alive()) return false
      state.run = answer
      state.readState = 'read'
      return true
    })
  }

  function pause(flowId: string): Promise<boolean> {
    if (!source.pauseRun) return Promise.resolve(false)
    return control(flowId, 'pause', (projectId, runId) => source.pauseRun!(projectId, runId))
  }

  function resume(flowId: string): Promise<boolean> {
    return control(flowId, 'resume', (projectId, runId) => source.resumeRun!(projectId, runId))
  }

  function stop(flowId: string): Promise<boolean> {
    return control(flowId, 'stop', (projectId, runId) => source.stopRun!(projectId, runId))
  }

  async function hold(flowId: string, nodeKey: string, on: boolean, answered?: (held: boolean) => void): Promise<boolean | null> {
    const projectId = deps.projectId(flowId)
    if (!source.writeCardHold || projectId === null) return null
    const state = stateOf(flowId)
    if (state.holding !== null || state.action) return null
    // The request belongs to this opening of the Flow: closing its tab (forget) or changing the project (clear) drops its
    // state, and a tab opened again gets a new one — an answer for an earlier one is not this tab's.
    const alive = () => deps.isOpen(projectId, flowId) && runs[flowId] === state
    state.holding = nodeKey
    state.error = null
    reads.delete(flowId)
    let held: boolean | null = null
    try {
      // Only the card setting: no run command follows, also not for a release (R: the next command opens it).
      held = await source.writeCardHold(projectId, flowId, nodeKey, on)
      if (alive() && state.run) state.run = withNodeHold(state.run, nodeKey, held)
    } catch (error) {
      if (alive()) state.error = failureOf('hold', error, ++failures)
    } finally {
      state.holding = null
    }
    if (!alive()) return null
    // The caller keeps the answer first, so the reads below are the ones sent after it.
    if (held !== null) answered?.(held)
    read(flowId)
    deps.refresh(flowId)
    return held
  }

  async function timeMachine(flowId: string, nodeKey: string): Promise<FlowTimeMachineOutcome> {
    const projectId = deps.projectId(flowId)
    if (!available || !source.timeMachine || projectId === null) return { kind: 'skipped' }
    const state = stateOf(flowId)
    if (state.action || state.approving !== null || state.holding !== null) return { kind: 'skipped' }
    state.action = 'time_machine'
    state.error = null
    reads.delete(flowId)
    let outcome: FlowTimeMachineOutcome
    try {
      const runId = await runIdOf(projectId, flowId, state)
      if (runId === null) throw Object.assign(new Error(''), { code: 'run_not_found' })
      const answer = await source.timeMachine(projectId, runId, nodeKey)
      if (deps.isOpen(projectId, flowId)) {
        state.run = answer.run
        state.readState = 'read'
      }
      outcome = { kind: 'done', result: answer.result }
    } catch (error) {
      outcome = timeMachineFailure(error)
    } finally {
      state.action = null
    }
    if (!deps.isOpen(projectId, flowId)) return outcome
    if (outcome.kind !== 'done') read(flowId)
    deps.refresh(flowId)
    return outcome
  }

  return {
    available,
    canApprove: false,
    canPause: available && !!source.pauseRun,
    read,
    run,
    pause,
    resume,
    stop,
    canHold: !!source.writeCardHold,
    canTimeMachine: available && !!source.timeMachine,
    hold,
    timeMachine,
    forget: (flowId) => {
      reads.delete(flowId)
      dropReread(flowId)
      stopCommandTimer(flowId)
      commandBackoff.delete(flowId)
      delete runs[flowId]
    },
    clear: () => {
      reads.clear()
      for (const flowId of [...commandTimers.keys()]) stopCommandTimer(flowId)
      commandBackoff.clear()
      for (const flowId of [...rereads.keys()]) dropReread(flowId)
      for (const flowId of Object.keys(runs)) delete runs[flowId]
    },
  }
}
