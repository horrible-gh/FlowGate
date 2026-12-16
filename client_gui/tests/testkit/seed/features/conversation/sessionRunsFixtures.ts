// Chat ids, run states and timeline readers shared by the run-tracking session specs.
import type { ChatRunState } from '@/features/conversation/api'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import type {
  ActivityAnchor,
  ChatSummary,
  CommandRequestActivity,
  ConversationTurn,
  TurnsPage,
  WorkChangeActivity,
} from '@/features/conversation/types'

export const RUNS_SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
export const RUNS_CHAT_A = 'p.m.0001.0002-CH'
export const RUNS_CHAT_B = 'p.m.0001.0003-CH'

/** Fresh chat rows for the given ids (A and B when none). */
export function chatRows(...ids: string[]): ChatSummary[] {
  return (ids.length ? ids : [RUNS_CHAT_A, RUNS_CHAT_B]).map((id) => ({ id, title: id === RUNS_CHAT_A ? 'A' : 'B', updatedAt: null }))
}

/** A finished, normally exited run of chat A that the server does not judge itself (no `succeeded`). */
export const NORMAL_RUN: ChatRunState = {
  runId: 'r1', docRef: RUNS_CHAT_A, actionScope: 'chat', groupId: RUNS_SCOPE.groupId,
  status: 'finished', endReason: 'exited', outcome: 'complete', exitCode: 0,
}
export const FINISHED_RUN: ChatRunState = { ...NORMAL_RUN, succeeded: true }
export const RUNNING_RUN: ChatRunState = { ...FINISHED_RUN, status: 'running', endReason: null, outcome: null, exitCode: null, succeeded: null }
export const FAILED_RUN: ChatRunState = { ...FINISHED_RUN, endReason: 'worker_error', outcome: 'none', exitCode: null, succeeded: false }
export const CANCELLED_RUN: ChatRunState = { ...FINISHED_RUN, endReason: 'cancelled', outcome: 'none', exitCode: null, succeeded: false }
/** What the server answers for a run that is still going: no `doc_ref`, nothing judged. */
export const LIVE_DETAIL: ChatRunState = { ...NORMAL_RUN, status: 'running', docRef: null, outcome: null, exitCode: null, endReason: null }

export function turnsPage(turns: ConversationTurn[] = [], cursor: number | null = null): TurnsPage {
  return { turns, headSeq: Math.max(0, ...turns.map((t) => t.seq)), nextAfterSeq: cursor, prevBeforeSeq: null, participants: [], myReadSeq: null }
}

export const after = (seq: number, state: ActivityAnchor['state'] = 'reply'): ActivityAnchor => ({ seq, position: 'after', state })
export const unplaced = (state: ActivityAnchor['state']): ActivityAnchor => ({ seq: null, position: null, state })

export function workChange(runId: string, anchor: ActivityAnchor, paths: string[] = ['src/a.ts'], createdAt: string | null = null): WorkChangeActivity {
  return {
    kind: 'change', id: runId, runId, createdAt, anchor, filesChanged: paths.length, insertions: paths.length, deletions: 0,
    files: paths.map((path) => ({ path, status: 'M', insertions: 1, deletions: 0 })),
  }
}

/** A command card without a run, so the run-history restore has nothing to judge for it. */
export function commandCard(id: string, anchor: ActivityAnchor, state: CommandRequestActivity['state'] = 'pending_approval'): CommandRequestActivity {
  return { kind: 'command', id, runId: null, createdAt: null, command: `git ${id}`, state, anchor }
}

export const statusCodes = (s: ConversationSession) => s.state.activities.filter((a) => a.kind === 'status').map((a) => a.code)
export const statusLines = (s: ConversationSession) => s.state.activities.filter((a) => a.kind === 'status')
/** Keys of the timeline items that are not status lines, in order. */
export const placedKeys = (s: ConversationSession) => s.timeline.value.filter((item) => item.kind !== 'status').map((item) => item.key)
export const changeCards = (s: ConversationSession) => s.state.activities.filter((a): a is WorkChangeActivity => a.kind === 'change')
export const commandStateOf = (s: ConversationSession, id: string) =>
  s.state.activities.find((a): a is CommandRequestActivity => a.kind === 'command' && a.id === id)?.state
