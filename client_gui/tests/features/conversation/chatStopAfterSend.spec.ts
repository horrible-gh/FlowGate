import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { AiRunState } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
// The browser key under which a stop that the server has not answered yet is kept.
const STOPS_KEY = 'flowgate.conversation.startStops'

type Overrides = Parameters<typeof createConversationSourceFake>[1]

function setup(init: Partial<ConversationFakeData> = {}, overrides: Overrides = {}) {
  const fake = createConversationSourceFake({
    chats: [{ id: A, title: 'stop', updatedAt: '2026-11-14T07:00:00Z' }],
    turns: { [A]: [conversationTurn(1, 'user', 'first', '2026-11-14T07:00:00Z')] },
    ...init,
  }, overrides)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  return { ...fake, session }
}

const argsOf = (calls: ConversationCall[], name: string) => calls.filter((c) => c.method === name).map((c) => c.args)
const noAnswer = () => new ConversationRequestError('timeout of 30000ms exceeded', null, null)
const dangerLines = (session: ReturnType<typeof setup>['session']) =>
  session.state.activities.filter((a) => a.kind === 'status' && (a as { tone?: string }).tone === 'danger')

beforeEach(() => sessionStorage.clear())

describe('stop right after the send', () => {
  it('a stop while the message is being stored keeps the message and starts no AI call', async () => {
    const { session, calls, once } = setup({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' } })
    await session.setScope(SCOPE)
    await settle()
    const post = deferred<{ turn: ReturnType<typeof conversationTurn>; headSeq: number }>()
    once('postTurn', () => post.promise)
    const sending = session.send('oops')
    await settle()
    expect(session.state.sending).toBe(true)
    expect(session.startStop.value).toBe('available')
    await session.stopRun()
    expect(session.startStop.value).toBe('requested')
    post.resolve({ turn: conversationTurn(2, 'user', 'oops', '2026-11-14T07:01:00Z'), headSeq: 2 })
    expect(await sending).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toHaveLength(0)
    expect(session.state.turns.map((t) => t.body)).toContain('oops')
    expect(session.state.notice?.code).toBe('start_stopped')
    expect(session.startStop.value).toBe('none')
  })

  it('a send that was not stopped still calls the AI', async () => {
    const { session, calls } = setup({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' } })
    await session.setScope(SCOPE)
    await settle()
    expect(await session.send('go')).toBe(true)
    await settle()
    expect(argsOf(calls, 'startChatRun')).toHaveLength(1)
  })

  it('a stop while the AI call is starting stops the press by its request id', async () => {
    const { session, calls, once } = setup({}, { cancelChatStart: async () => ({ state: 'cancelled', runId: null }) })
    await session.setScope(SCOPE)
    await settle()
    const start = deferred<string | null>()
    once('startChatRun', () => start.promise)
    const pressing = session.invokeAi()
    await settle()
    expect(session.state.runId).toBe('starting')
    expect(session.startStop.value).toBe('available')
    await session.stopRun()
    const requestId = argsOf(calls, 'startChatRun')[0][2]
    expect(argsOf(calls, 'cancelChatStart')).toContainEqual([A, requestId])
    expect(session.state.runId).toBeNull()
    expect(session.state.cancelling).toBe(false)
    expect(session.state.notice?.code).toBe('start_stopped')
    // The /start still on its way is refused by the server; nothing more is shown.
    start.reject(conversationRequestError(409, 'stopped', 'start_cancelled'))
    await pressing
    await settle()
    expect(session.state.runId).toBeNull()
    expect(dangerLines(session)).toEqual([])
    expect(sessionStorage.getItem(STOPS_KEY)).toBeNull()
  })

  it('a stop while the run is being admitted follows the run the server stops', async () => {
    const run: AiRunState = { runId: 'run-9', status: 'finished', endReason: 'cancelled', outcome: 'none', exitCode: null,
      docRef: A, actionScope: 'chat', groupId: null } as AiRunState
    const { session, calls, once } = setup({ runDetails: { 'run-9': run } }, { cancelChatStart: async () => ({ state: 'cancel_pending', runId: null }) })
    await session.setScope(SCOPE)
    await settle()
    const start = deferred<string | null>()
    once('startChatRun', () => start.promise)
    const pressing = session.invokeAi()
    await settle()
    await session.stopRun()
    expect(session.state.runId).toBe('starting')
    expect(session.state.cancelling).toBe(true)
    expect(session.startStop.value).toBe('requested')
    start.resolve('run-9')
    await pressing
    await settle()
    expect(argsOf(calls, 'fetchRun')).toContainEqual(['run-9'])
    expect(session.state.runId).toBeNull()
    expect(session.state.cancelling).toBe(false)
    expect(dangerLines(session)).toEqual([])
  })

  it('a stop with no answer is shown as unconfirmed and delivered again after an F5', async () => {
    const { session, calls, once } = setup({}, { cancelChatStart: async () => { throw noAnswer() } })
    await session.setScope(SCOPE)
    await settle()
    const start = deferred<string | null>()
    once('startChatRun', () => start.promise)
    const pressing = session.invokeAi()
    await settle()
    await session.stopRun()
    const requestId = argsOf(calls, 'startChatRun')[0][2]
    expect(session.state.notice?.code).toBe('cancel_unconfirmed')
    expect(session.state.cancelling).toBe(false)
    expect(session.state.runId).toBe('starting') // the button can be pressed again
    expect(session.startStop.value).toBe('available')
    expect(JSON.parse(sessionStorage.getItem(STOPS_KEY) ?? '[]')).toMatchObject([{ chatId: A, requestId }])

    // A new page (session) sends the kept stop once and forgets it on the answer.
    const reloaded = createConversationSourceFake({}, { cancelChatStart: async () => ({ state: 'cancelling', runId: 'run-1' }) })
    createConversationSession({ source: reloaded.source, sleep: async () => undefined })
    await settle()
    expect(argsOf(reloaded.calls, 'cancelChatStart')).toContainEqual([A, requestId])
    expect(sessionStorage.getItem(STOPS_KEY)).toBeNull()

    start.resolve(null)
    await pressing
  })

  it('a refused stop says so and lets the call go on', async () => {
    const { session, calls, once } = setup({}, { cancelChatStart: async () => { throw conversationRequestError(500, 'boom') } })
    await session.setScope(SCOPE)
    await settle()
    const start = deferred<string | null>()
    once('startChatRun', () => start.promise)
    const pressing = session.invokeAi()
    await settle()
    await session.stopRun()
    expect(session.state.notice?.code).toBe('cancel_failed')
    expect(session.state.cancelling).toBe(false)
    expect(sessionStorage.getItem(STOPS_KEY)).toBeNull()
    start.resolve(null)
    await pressing
  })

  it('without the stop port a starting call cannot be stopped (as before)', async () => {
    const { session, calls, once } = setup()
    await session.setScope(SCOPE)
    await settle()
    const start = deferred<string | null>()
    once('startChatRun', () => start.promise)
    const pressing = session.invokeAi()
    await settle()
    await session.stopRun()
    expect(session.state.runId).toBe('starting')
    expect(session.state.cancelling).toBe(false)
    expect(argsOf(calls, 'cancelRun')).toHaveLength(0)
    start.resolve(null)
    await pressing
  })
})
