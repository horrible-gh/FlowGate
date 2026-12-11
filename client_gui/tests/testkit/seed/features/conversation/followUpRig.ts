// Rig for the conversation specs of follow-up marks, the reply-now press and the Flow wait: a source fake with two chats and a session over it.
import { expect, onTestFinished } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import {
  createConversationSession, FLOW_WAIT_POLL_MS, RUN_POLL_MS, type ConversationSession,
} from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { AiRunState } from '@/features/conversation/types'
import {
  conversationTurn as turn, createConversationSourceFake, type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

export const FU_SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
export const FU_CHAT_A = 'p.m.0001.0002-CH'
export const FU_CHAT_B = 'p.m.0001.0004-CH'

function track(session: ConversationSession): ConversationSession {
  onTestFinished(() => session.dispose())
  return session
}

/**
 * A session over a source fake: chat A (a question and an answer), chat B (empty), one run going on (`run-live`, polled
 * running and then finished) and the send action [AI 호출]. `init` and `overrides` change any of it.
 */
export function followUpRig(init: Partial<ConversationFakeData> = {}, overrides: Partial<ConversationSource> = {}) {
  const fake = createConversationSourceFake({
    chats: [
      { id: FU_CHAT_A, title: 'Chat', updatedAt: '2026-11-17T06:00:00Z' },
      { id: FU_CHAT_B, title: 'Other', updatedAt: '2026-11-17T05:00:00Z' },
    ],
    turns: { [FU_CHAT_A]: [turn(1, 'user', 'first question'), turn(2, 'ai', 'earlier answer', null, { basedOnSeq: 1 })], [FU_CHAT_B]: [] },
    settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' },
    activeRun: 'run-live',
    runs: { 'run-live': ['running', 'finished'] },
    ...init,
  }, overrides)
  const session = track(createConversationSession({ source: fake.source }))
  return {
    ...fake,
    session,
    /** The argument lists of the calls of one source method, oldest first. */
    callsOf: (method: string): unknown[][] => fake.calls.filter((call) => call.method === method).map((call) => call.args),
    countOf: (method: string): number => fake.calls.filter((call) => call.method === method).length,
    /** The next call of `method` is refused with `error`. */
    failNext: (method: keyof ConversationSource & string, error: unknown) => fake.once(method, () => Promise.reject(error)),
    /** A session over the same source and browser storage, as after a reload. */
    reload: (): ConversationSession => track(createConversationSession({ source: fake.source })),
  }
}

/** Opens the scope the specs work in and lets its first reads land. */
export async function openScope(session: ConversationSession): Promise<void> {
  await session.setScope(FU_SCOPE)
  await settle(6)
}

/** Lets the AI run polls go on with the fake clock: every sleep that ends starts the next one, which runs too. */
export async function runsGoOn(clock: FakeClock): Promise<void> {
  await clock.advance(RUN_POLL_MS * 10)
  await settle(6)
}

/** The AI run ends on the server: it is no longer the chat's active run, and the poll that watches it goes on. */
export async function endRun(clock: FakeClock, data: ConversationFakeData): Promise<void> {
  data.activeRun = null
  await runsGoOn(clock)
}

/** One look of the Flow wait: the clock moves by its poll interval and what that wakes runs. */
export async function flowTick(clock: FakeClock): Promise<void> {
  await clock.advance(FLOW_WAIT_POLL_MS)
  await settle(8)
}

/** A run as the server reports it; a finished one was ended by a stop (`cancelled`) unless `extra` says otherwise. */
export function runState(runId: string, status: 'running' | 'finished', extra: Partial<AiRunState> = {}): AiRunState {
  return {
    runId, status, endReason: status === 'finished' ? 'cancelled' : null, outcome: null, exitCode: null,
    docRef: FU_CHAT_A, actionScope: 'chat', groupId: FU_SCOPE.groupId,
    ...(status === 'finished' ? { finishedAt: new Date(Date.now() + 1000).toISOString() } : {}),
    ...extra,
  }
}

/** A finished run with its end reason; `exited` completes, any other end leaves no outcome. */
export function finishedRun(runId: string, endReason: string, extra: Partial<AiRunState> = {}): AiRunState {
  return {
    runId, status: 'finished', endReason, outcome: endReason === 'exited' ? 'complete' : 'none', exitCode: endReason === 'exited' ? 0 : null,
    docRef: FU_CHAT_A, actionScope: 'chat', groupId: FU_SCOPE.groupId, finishedAt: new Date(Date.now() + 1000).toISOString(), ...extra,
  }
}

/** The seqs of the person's messages on screen that wait for the chat's next answer, oldest first. */
export const waitingSeqs = (session: ConversationSession): number[] =>
  session.timeline.value.filter((item) => item.kind === 'message' && 'waiting' in item && item.waiting)
    .map((item) => (item.kind === 'message' ? item.turn.seq : 0))

/** The timeline's follow-up line ("이어 답변 대기"), or undefined. */
export const followUpLine = (session: ConversationSession) =>
  session.timeline.value.find((item) => item.kind === 'status' && item.activity.kind === 'status' && item.activity.code === 'follow_up_waiting')

/** The timeline's status line with `code`, or undefined. */
export const statusLine = (session: ConversationSession, code: string) =>
  session.timeline.value.find((item) => item.kind === 'status' && item.activity.kind === 'status' && item.activity.code === code)

/** The timeline's error lines of the chat. */
export const errorLines = (session: ConversationSession) =>
  session.timeline.value.filter((item) => item.kind === 'status' && item.activity.kind === 'status' && item.activity.chatError)

/** The chat is open with one run going on and one message of the person waiting behind it. */
export async function waitingChat(init: Partial<ConversationFakeData> = {}) {
  const rig = followUpRig(init)
  await openScope(rig.session)
  expect(rig.session.state.runId).toBe('run-live')
  expect(await rig.session.send('no, I meant the admin login')).toBe(true)
  await settle(6)
  expect(rig.session.followUp.value).toMatchObject({ waitingSeqs: [101], count: 1, stopping: false })
  return rig
}
