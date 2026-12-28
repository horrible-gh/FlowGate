// Graph run, time machine and role wait / submission types of a Flow, re-exported by types.ts.
import type { ReportPolicyRecord, UncarriedChanges } from './canvasTypes'

// the Graph run of a Flow (S5: start / current / stop / resume). The top
// band's "다음 단계" · "전체 실행" · "중지" drive it; the Canvas shows the node states it causes.
// one run per Flow (`running` | `paused` | `stopping` | `idle`): the step / full command,
// Pause, Stop and Resume, with the idle reason, the execution counts and each node's integration / Hold.

/** One node of a run (P0008 S5-4 `node_runs[]`). */
export interface FlowRunNode extends RoleRunFields {
  nodeKey: string
  /** `pending` | `open` | `review` | `done` | `rejected` … (open key, as sent). */
  status: string
  resultDocId: string | null
  /** the card waits for its approval; absent when not sent. */
  awaitingApproval?: boolean
  /** `instruction` | `result` | null; absent when not sent. */
  stage?: string | null
  /** the node attempt's result integration status (open key) or null; absent when not sent. */
  integrationStatus?: string | null
  /** the integration's reason (open key, e.g. `verification_failed`) or null; absent when not sent. */
  integrationReason?: string | null
  /** the card (node key) whose merge this card's merge waits for, or null; absent when not sent. */
  integrationBlockedBy?: string | null
  /** the card is held; absent when not sent. */
  hold?: boolean
  /** the card is discarded; absent when not sent. */
  discarded?: boolean
  /** the card's AI asked a question still unanswered; absent when not sent. */
  question?: boolean
  /**
   * whose turn the card's unanswered question is (`question_state`) — `ai_answering`
   * (an AI holds one of them: "AI 답변 중") or `awaiting_human` ("사람 답 대기"); null with no question. Absent when not sent.
   */
  questionState?: FlowQuestionState | null
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /** the questions the card's own AI asked on any document of the Flow, answered ones too; absent when not sent. */
  raisedQuestions?: readonly FlowRaisedQuestion[]
  /**
   * the card is running now — the card settings' running lock a title save is refused by
   * (`node_running`; actually running — an AI execution of it requested / running, or its AI
   * review — never merely open); absent when not sent.
   */
  nodeRunning?: boolean
  /** the node attempt's running / requested AI executions; absent when not sent. */
  runningExecutionCount?: number
  requestedExecutionCount?: number
  /** the node's current attempt (active, else last ended), null when none; absent when not sent. */
  attemptId?: string | null
  /** (B-2): why the result was not approved automatically while the card awaits its approval (the latest B-1 reason, e.g. `approval_refused`, `review_not_passed:review_count_exhausted`), or null; absent when not sent. */
  reviewExhaustionApproval?: { review_count?: number | null; stage?: string | null; doc_id?: string | null; revision_no?: number | null; left_broken?: number | null } | null
  /** the server approved the test card itself: every case was judged, only the review verdict was missing. */
  judgedApproval?: { doc_id?: string | null; revision_no?: number | null } | null
  /** the broken cases (불량) a stopped test card holds now, or null; absent when not sent. */
  leftBroken?: number | null
  approvalWaitReason?: string | null
  /** the report section's policy rejections of the attempt and its "방침 미충족" mark, null when none; absent when not sent. */
  reportPolicy?: ReportPolicyRecord | null
  /** the earlier attempts' uncommitted changes not carried over, null when none; absent when not sent. */
  uncarriedChanges?: UncarriedChanges | null
  /** abandoned gate recovery waits for the existing Time Machine. */
  gateRecoveryResetRequired?: boolean
  /** the card's result is merged into the target branch or pushed: a rewind cannot take it back. Absent when not sent. */
  alreadyPublished?: boolean
}

/** A Graph run (P0008 S5-4). */
export interface FlowRun {
  runId: string
  flowId: string
  revisionNo: number | null
  /** `running` | `paused` | `stopping` | `idle` (open key, as sent). */
  status: string
  /** the run's last command, `step` | `full` (open key), or null when not sent. */
  mode: string | null
  /** The node key of the subflow the command runs the inside of; absent = the whole Flow. */
  subflow?: string
  /**
   * why an idle run is idle — `completed` | `no_targets` | `waiting_approval` |
   * `blocked_rejected` | `error` | `stopped` | `merge_conflict` | `hold` | `step_done` (open key) — or null.
   */
  idleReason: string | null
  /** the run's running / requested AI executions and the Flow's limit (null: not sent). */
  runningExecutionCount: number
  requestedExecutionCount: number
  executionLimit: number | null
  openNodeKeys: string[]
  /** Present when the server answered with the nodes (start / current / gate decision). */
  nodeRuns: FlowRunNode[] | null
  lastEventSeq: number
  /**
   * cards approved while the run was stopped whose successors wait for
   * the run to go on ("Stopped · N next cards waiting"), and their node keys (sorted). 0 / [] when not sent.
   */
  pendingPropagationCount: number
  pendingNodeKeys: string[]
  /**
   * (B-6): the requesting user may approve the run's cards (`viewer.can_approve`, the card approval
   * route's own judgement). Absent when not sent (an older server): no [승인].
   */
  viewerCanApprove?: boolean
  /**
   * (W1): an automatic Q&A responder answers a question of the idle run's card now (`qa_responding`,
   * the server's word; the header holds "다음 단계" / "전체 실행" on it). Absent when not sent (an older server).
   */
  qaResponding?: boolean
  /**
   * the run's Q-answer AIs (`qa_responders`), one per question an AI holds — shown to
   * whoever reads the run as "<card name> · Q Answer". Absent when not sent (an older server).
   */
  qaResponders?: FlowQaResponder[]
}

/**
 * what a Graph Time Machine did (`time_machine`): the operation, the server's impact
 * (the node and every node below it that it took back) and what changed. Lists are [] and counts 0 when not sent.
 */
export interface FlowRunTimeMachine {
  operationId: string | null
  /** `completed` (open key, as sent), or null. */
  operationStatus: string | null
  nodeKey: string
  /** The impact's node keys (the selected node and its downstream, by the server's execution history). */
  impactNodeKeys: string[]
  /** The nodes set back to pending. */
  resetNodeKeys: string[]
  /** The documents opened again. */
  reopenedDocumentIds: string[]
  /** The integration commits reverted on the group branch. */
  revertedCommitCount: number
  /** The attempts invalidated. */
  invalidatedAttemptCount: number
  revokedTokenCount: number
  /** The run's idle reason after it, or null. */
  idleReason: string | null
  /** `operationStatus` `conflict` — the files that differ from "after", parked in the conflict window ([] otherwise). */
  conflictFiles?: string[]
  /** The parked conflict session's merge id, or null. */
  conflictMergeId?: number | null
  /** the card whose files are in the conflict window, or null. */
  conflictNodeKey?: string | null
  /** the cards done so far, newest first (`outcome` `reverted` / `empty`). */
  revertSteps?: FlowRunTimeMachineStep[]
  /** the cards still waiting behind the conflict, in order. */
  waitingNodeKeys?: string[]
}

/** one card of a Graph Time Machine done (its revert commit, or none when nothing of it was left). */
export interface FlowRunTimeMachineStep {
  nodeKey: string
  revertCommit: string | null
  outcome: string | null
}

/** one reason a Graph Time Machine was refused (409 `graph_time_machine_blocked`). */
export interface FlowRunTimeMachineReason {
  code: string
  /** The server's sentence (x-locale), or ''. */
  message: string
}

/** a refused Graph Time Machine's assessment as sent in the refusal's params. */
export interface FlowRunTimeMachineRefusal {
  reasons: FlowRunTimeMachineReason[]
  /** The impact's node keys the assessment found ([] when not sent). */
  impactNodeKeys: string[]
}

/** what a card approval did. */
export interface FlowRunApproval {
  nodeKey: string
  /** The card's documents in the order they are approved (instruction first, the result last). */
  targetDocIds: string[]
  /** The documents this approval approved. */
  approvedDocIds: string[]
}

/** P-1 §6: read-only role assignment facts, absent on older servers. */
export interface RoleWaitReason { code: string; role: string | null; stage: string | null; seq: number | null; detail: string | null }
export interface RoleSubmission { docId: string | null; revisionNo: number | null; rejectionCount: number | null }
export interface RoleStageAssignment {
  stage: string | null; seq: number | null; current: boolean; role: string | null
  actor: string | null; actorReason: string | null; providerId: string | null; providerName: string | null
  roleValue: import('../ai/roles/types').AiRoleValue | null
  source: string | null; cause: string | null
  plan: { instructionType: string | null; resultType: string | null } | null
  reusedDocId: string | null; reviewRounds: number | null; reworkProviderId: string | null
  author: string | null; authorProviderId: string | null; basis: RoleSubmission | null
  decidedAt: string | null; stageState: string | null; failCause: string | null; verdict: string | null
  intent: { kind: string | null; execId: string | null } | null
}
export interface RoleRunFields {
  readonly intervention?: { readonly kind: string; readonly reason: string | null; readonly stop_detail?: string | null } | null
  readonly gate?: import('@/features/document').RunGateState | null
  waitReason?: RoleWaitReason | null
  stageAssignments?: RoleStageAssignment[] | null
  approvalWaitSubmission?: RoleSubmission | null
}

/** whose turn a card's unanswered question is (`node_runs[].question_state`). */
export type FlowQuestionState = 'ai_answering' | 'awaiting_human'

/** One question a card's own AI asked: its id and the document it hangs on. */
export interface FlowRaisedQuestion {
  readonly itemId: number
  readonly docId: string
  readonly docType: string | null
}

/**
 * one Q-answer AI of a run read (`qa_responders[]`): the server's label
 * ("<card name> · Q Answer"), the card, the question and its responder. `state`: `answering` (a responder run works),
 * `starting` (none claimed it yet / between retries) or `retry_wait` (fast retries spent, the next try waits) — all the
 * AI's turn (open key, as sent).
 */
export interface FlowQaResponder {
  label: string
  nodeKey: string
  cardName: string
  itemId: number | null
  seq: number | null
  docId: string | null
  responderRunId: string | null
  providerId: string | null
  state: string
}
