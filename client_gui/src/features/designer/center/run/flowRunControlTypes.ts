// Types of the Flow run control (flowRunControl.ts re-exports the public ones).
import type { CardApprovalFailureView, CardApprovalRefusal } from '../graph/cardStateView'
import type { FlowGraphSource, FlowRunInfo, FlowTimeMachineRefusal, FlowTimeMachineResult } from '../graph/flowGraphSource'
import type { RunCommandStore } from './runCommandStore'
import type { RunBlockage, RunFailureDiagnostic } from './runFailureDiagnostic'
import type { RunCommandIdentity } from '@/features/project/flowRunApi'

export type FlowRunMode = 'next' | 'all'

/** flowgate.v02.0061 T#14: what this tab is doing to the run — a command, Pause, Resume or Stop (T#15: or 되돌리기). */
export type FlowRunAction = FlowRunMode | 'pause' | 'resume' | 'stop' | 'time_machine'

/**
 * how a Graph Time Machine ended — done (what it did), blocked (the server's reasons and the
 * impact it found; nothing changed), failed (another refusal or no answer), or skipped (nothing was sent: another
 * action of the Flow is answered, or the source has no Time Machine).
 */
export type FlowTimeMachineOutcome =
  | { readonly kind: 'done'; readonly result: FlowTimeMachineResult }
  | ({ readonly kind: 'blocked'; readonly code: string | null; readonly message: string } & FlowTimeMachineRefusal)
  | { readonly kind: 'failed'; readonly code: string | null; readonly status: number | null; readonly message: string }
  | { readonly kind: 'skipped' }

export type FlowRunFailureStage = 'command_lookup' | 'before_prepare' | 'save_draft' | 'revision' | 'prepare' | 'start' | 'target_read' | 'pause' | 'resume' | 'stop'

export interface RunCommandRecovery {
  readonly key: 'unconfirmed' | 'stale' | 'legacy' | 'corrupt' | 'storage_failed' | 'confirmed' | 'flow_gone' | 'legacy_stale'
  readonly retry: () => Promise<void>
  readonly voidPrevious: (() => Promise<void>) | null
  readonly discardCorrupt: (() => Promise<void>) | null
}

export interface FlowRunFailureContext {
  readonly responseStatus?: number | null
  readonly transport?: 'no_response' | 'http_error' | 'unreadable_2xx'
  readonly commandRequestId?: string | null
  readonly baseline?: { readonly state: 'run' | 'none' | 'unread'; readonly runId: string | null; readonly status: string | null; readonly lastEventSeq: number | null }
  readonly scope: string
  readonly publicationId: string
  readonly localRequestId: string
  readonly serverRequestId: string | null
  readonly action: 'start' | 'pause' | 'resume' | 'stop'
  readonly mode: FlowRunMode | null
  readonly stage: FlowRunFailureStage
  readonly projectId: string
  readonly flowId: string
  readonly flowLabel: string | null
  /** A start POST addresses a Flow, never a run inferred from a later GET. */
  readonly targetRunId: string | null
  readonly baselineRunId: string | null
  readonly outcome: 'rejected' | 'unconfirmed' | 'failed'
  readonly observation: { readonly state: 'pending' | 'read' | 'failed'; readonly runId: string | null; readonly status: string | null; readonly lastEventSeq?: number | null }
  /** 0156 T1 R2: the exception name of a client failure (diagnosis only; never its message or stack). */
  readonly errorName?: string | null
  /** 0156 T1 R3: the server code behind `ai_setup_check_failed` (diagnosis only). */
  readonly causeCode?: string | null
}

export interface FlowRunFailure extends Partial<FlowRunFailureContext> {
  /**
   * What was refused: a run button (`run`), a card's [승인] (`approval`, flowgate.v02.0056 F2-1) or a card's Hold
   * 설정 / 해제 (`hold`, flowgate.v02.0061 T#15).
   */
  readonly kind: 'run' | 'approval' | 'hold'
  /** The server's error code, or null (transport / unknown failure). */
  readonly code: string | null
  /** The HTTP status, or null (no answer). */
  readonly status: number | null
  readonly message: string
  /** flowgate.v02.0056 F2-1: how a refused [승인] is worded and handled (cardStateView), else null. */
  readonly approval: CardApprovalFailureView | null
  /** flowgate.v02.0056 F2-1: what a refused [승인] names in its params (cardApprovalRefusalOf), else null. */
  readonly refusal: CardApprovalRefusal | null
  /** Safe server-named adoption blockers; absent for legacy producers. */
  readonly blocked?: RunBlockage | null
  /** Grows with every refusal, so the same refusal twice is still told apart. */
  readonly seq: number
}

/** whether `run` is confirmed — `read` only; the others tell no run status. */
export type FlowRunReadState = 'unread' | 'reading' | 'read' | 'failed'

export interface FlowRunState {
  /** Only a command block or registry found writes this signal. The Shell arms its result directly. */
  confirmedCommand?: RunCommandIdentity
  commandRecovery?: RunCommandRecovery
  /** The Flow's run as last read (running / paused / stopping / idle), or null. */
  run: FlowRunInfo | null
  /** whether `run` is the confirmed run (`read`) — null then means no run. */
  readState: FlowRunReadState
  /** What this tab is doing to the run now, or null. */
  action: FlowRunAction | null
  /** flowgate.v02.0056 F2-1: the card whose [승인] is being answered (its node key), or null. */
  approving: string | null
  /** flowgate.v02.0061 T#15: the card whose Hold 설정 / 해제 is being answered (its node key), or null. */
  holding: string | null
  error: FlowRunFailure | null
}

export interface FlowRunControlDeps {
  readonly commandStore?: RunCommandStore
  readonly username?: () => string | null
  readonly flowLabel?: (flowId: string) => string | null
  readonly diagnose?: (record: RunFailureDiagnostic) => void
  readonly beforePrepare?: (flowId: string, mode: FlowRunMode) => Promise<boolean>
  readonly canProceed?: (flowId: string) => boolean
  /**
   * A: waits for what `canProceed` reads but has no answer for yet (the archive state a Canvas
   * re-read asks again). Resolves true when it waited for something (ask `canProceed` again), false when nothing is
   * pending (its no is a real no).
   */
  readonly settle?: (flowId: string) => Promise<boolean>
  readonly source: FlowGraphSource
  readonly projectId: (flowId: string) => string | null
  /** Whether the Flow is still open in this project (a late answer for a closed tab is dropped). */
  readonly isOpen: (projectId: string, flowId: string) => boolean
  /** Confirms the edited draft first (an idle Flow only); whether the command may go (FlowCenter `prepareRun`). */
  readonly prepare: (flowId: string) => boolean | Promise<boolean>
  readonly hasDraftToConfirm?: (flowId: string) => boolean
  /** Finish pending draft saves before the server reads the candidate; never confirms. */
  readonly saveDraftBeforeCheck?: (flowId: string) => Promise<boolean>
  /** Reads the Flow's Canvas again in the background. */
  readonly refresh: (flowId: string) => void
}

export interface FlowRunControl {
  /** The source can run Flows (a sample source cannot). */
  readonly available: boolean
  /** the source can also approve a card of a run. */
  readonly canApprove: boolean
  /** the source can pause a run. */
  readonly canPause: boolean
  /**
   * Reads the Flow's current run (after a Canvas read, on a run event). A failed read keeps the run last read but marks
   * it unconfirmed (`readState` `failed`).
   */
  read(flowId: string): void
  /** 다음 단계 / 전체 실행: one step / full command on an idle Flow. Resolves whether the server took it. */
  run(flowId: string, mode: FlowRunMode): Promise<boolean>
  /** flowgate.v02.0061 T#14 일시정지: running -> paused. Resolves whether it paused. */
  pause(flowId: string): Promise<boolean>
  /** flowgate.v02.0061 T#14 재개: the paused run goes on with its own command. Resolves whether it went on. */
  resume(flowId: string): Promise<boolean>
  /** 중지 (T#7 Stop) of a running or paused run. Resolves whether the server took it (stopping, or idle at once). */
  stop(flowId: string): Promise<boolean>
  /** the source can hold / release cards. */
  readonly canHold: boolean
  /** the source has the Graph Time Machine. */
  readonly canTimeMachine: boolean
  /**
   * sets (true) / releases (false) the Hold of card `nodeKey`. Resolves whether it is held now,
   * or null when nothing changed (refused — kept as `error`, kind `hold` — or another Hold of the Flow is answered) or
   * the answer belongs to no open tab any more (the tab closed — also when opened again since — or the project changed).
   * `answered` is told the Hold answered, before the run and the Canvas are read again. Never a run command.
   */
  hold(flowId: string, nodeKey: string, on: boolean, answered?: (held: boolean) => void): Promise<boolean | null>
  /** the Graph Time Machine of the run's done card `nodeKey` (and everything below it). */
  timeMachine(flowId: string, nodeKey: string): Promise<FlowTimeMachineOutcome>
  forget(flowId: string): void
  clear(): void
}
