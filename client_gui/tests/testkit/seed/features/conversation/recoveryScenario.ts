// Two chats of one Flow and an AI run whose answer a test changes while the session runs.
import type { ChatRunState } from '@/features/conversation/api'
import type { AiRunState, WorkChangeActivity } from '@/features/conversation/types'
import { conversationTurn, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, RECOVERY_SCOPE, openSession, type OpenOptions } from '@testkit/seed/features/conversation/recoverySession'

export const FINISHED: ChatRunState = {
  runId: 'r1', docRef: RECOVERY_CHAT_A, actionScope: 'chat', groupId: RECOVERY_SCOPE.groupId,
  status: 'finished', endReason: 'exited', outcome: 'complete', exitCode: 0, succeeded: true,
}

export const RUNNING: ChatRunState = { ...FINISHED, status: 'running', endReason: null, outcome: null, exitCode: null, succeeded: null }

/** What every run lookup answers: `detail` with the asked run id. A test replaces `detail` while the session runs. */
export interface RunAnswer {
  detail: ChatRunState
}

/** The run change a finished run leaves, anchored after turn `seq`. */
export function runChange(runId: string, seq: number): WorkChangeActivity {
  return {
    kind: 'change', id: runId, runId, createdAt: null, anchor: { seq, position: 'after', state: 'reply' },
    filesChanged: 1, insertions: 1, deletions: 0, files: [{ path: 'src/a.ts', status: 'M', insertions: 1, deletions: 0 }],
  }
}

/**
 * The Flow with chat A (one user turn "start", listed first so it opens first) and chat B ("other chat"). Every run
 * lookup answers `run.detail`, which starts as `detail`: a finished run of chat A.
 */
export async function openRecoveryChat(init: Partial<ConversationFakeData> = {}, open: OpenOptions = {}, detail: ChatRunState = FINISHED) {
  const run: RunAnswer = { detail }
  const opened = await openSession(
    {
      chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }, { id: RECOVERY_CHAT_B, title: 'B', updatedAt: null }],
      turns: { [RECOVERY_CHAT_A]: [conversationTurn(1, 'user', 'start')], [RECOVERY_CHAT_B]: [conversationTurn(1, 'user', 'other chat')] },
      ...init,
    },
    { ...open, overrides: { fetchRun: async (runId) => ({ ...run.detail, runId }), ...open.overrides } },
  )
  return { ...opened, run }
}

/** A completed run of chat A as the run lookup reports it. */
export const COMPLETE_RUN: AiRunState = {
  runId: 'r1', docRef: RECOVERY_CHAT_A, groupId: RECOVERY_SCOPE.groupId, status: 'finished', endReason: 'exited', outcome: 'complete', exitCode: 0,
}

/** Details that no longer belong to run r1 of chat A, with the fields the diagnostics must name. */
export const RUN_MISMATCHES: Array<[Partial<AiRunState>, string[]]> = [
  [{ docRef: RECOVERY_CHAT_B }, ['docRef']],
  [{ docRef: null }, ['docRef']],
  [{ runId: 'foreign' }, ['runId']],
  [{ actionScope: 'new' }, ['actionScope']],
  [{ groupId: 'p.m.9999' }, ['groupId']],
  [{ runId: 'foreign', docRef: RECOVERY_CHAT_B, actionScope: 'new', groupId: 'p.m.9999' }, ['runId', 'docRef', 'actionScope', 'groupId']],
]
