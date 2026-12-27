import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { readLocalChatErrors, redactChatError } from '@/features/conversation/chatErrors'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { replaceServerActivities } from '@/features/conversation/timeline'
import type { AiRunState, CommandRequestActivity, StatusActivity } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'

type Overrides = Parameters<typeof createConversationSourceFake>[1]

function setup(init: Partial<ConversationFakeData> = {}, overrides: Overrides = {}) {
  const fake = createConversationSourceFake({
    chats: [
      { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
      { id: B, title: 'Other', updatedAt: '2026-10-05T08:00:00Z' },
    ],
    turns: {
      [A]: [conversationTurn(1, 'user', 'look', '2026-10-06T08:02:00Z'), conversationTurn(2, 'user', 'run the build', '2026-10-06T08:03:00Z')],
      [B]: [conversationTurn(1, 'user', 'other chat', '2026-10-05T08:00:00Z')],
    },
    ...init,
  }, overrides)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  return { session, ...fake }
}

const argsOf = (calls: ConversationCall[], name: string) => calls.filter((c) => c.method === name).map((c) => c.args)
const errorLines = (session: ReturnType<typeof setup>['session']) =>
  session.state.activities.filter((a): a is StatusActivity => a.kind === 'status' && !!a.chatError)

beforeEach(() => {
  localStorage.clear()
})

describe('chat errors are part of the history', () => {
  it('a refused AI call is a line at its time, recorded on the server and read back on reopening', async () => {
    const { session, once, calls } = setup()
    await session.setScope(SCOPE)
    await settle()
    once('startChatRun', async () => { throw conversationRequestError(503, 'AI provider unavailable') })
    await session.invokeAi()
    await settle()
    expect(session.state.notice).toBeNull()
    expect(errorLines(session)).toMatchObject([{ code: 'invoke_failed', tone: 'danger', text: 'AI provider unavailable' }])
    expect(errorLines(session)[0].createdAt).toEqual(expect.any(String))
    expect(argsOf(calls, 'recordChatError')).toHaveLength(1)
    expect(readLocalChatErrors('guest', A)).toEqual([])

    // Another chat and back: the line comes back from the server's activity read, once.
    await session.selectChat(B)
    await settle()
    expect(errorLines(session)).toEqual([])
    await session.selectChat(A)
    await settle()
    expect(errorLines(session)).toMatchObject([{ code: 'invoke_failed', text: 'AI provider unavailable' }])
    // Placed by its time: after the earlier turns, a message sent later goes after it.
    const keys = session.timeline.value.map((item) => item.key)
    expect(keys.indexOf(`status:${errorLines(session)[0].id}`)).toBeGreaterThan(keys.indexOf('turn:2'))
  })

  it('a refusal the server could not record stays in this browser (no secret) and comes back from there', async () => {
    const { session } = setup({}, {
      postTurn: async () => { throw new ConversationRequestError('refused Authorization: Bearer abc.def', 422, null) },
      recordChatError: async () => { throw new ConversationRequestError('network down', null, null) },
    })
    await session.setScope(SCOPE)
    await settle()
    expect(await session.send('hello')).toBe(false)
    await settle()
    const kept = readLocalChatErrors('guest', A)
    expect(kept).toMatchObject([{ code: 'send_failed' }])
    expect(kept[0].message).not.toContain('abc.def')
    expect(JSON.stringify(localStorage)).not.toContain('abc.def')
    await session.selectChat(B)
    await session.selectChat(A)
    await settle()
    expect(errorLines(session)).toMatchObject([{ code: 'send_failed', id: `chat-error:${kept[0].id}` }])
  })

  it('a send that got no answer adds no line: its bubble says so', async () => {
    const { session, calls } = setup({}, {
      postTurn: async () => { throw new ConversationRequestError('network down', null, null) },
    })
    await session.setScope(SCOPE)
    await settle()
    expect(await session.send('hello')).toBe(false)
    await settle()
    expect(errorLines(session)).toEqual([])
    expect(argsOf(calls, 'recordChatError')).toHaveLength(0)
    expect(readLocalChatErrors('guest', A)).toEqual([])
    expect(session.state.pending).toMatchObject([{ body: 'hello', failed: true, failure: { reason: 'network' } }])
  })

  it('a record the server could not take is kept in this browser instead', async () => {
    const { session, once } = setup()
    await session.setScope(SCOPE)
    await settle()
    once('recordChatError', async () => { throw conversationRequestError(500, 'store down') })
    once('startChatRun', async () => { throw conversationRequestError(422, 'refused') })
    await session.invokeAi()
    await settle()
    expect(readLocalChatErrors('guest', A)).toMatchObject([{ code: 'invoke_failed', message: 'refused' }])
  })

  it('the server copy of an error replaces the one placed here (never twice)', () => {
    const local: StatusActivity = { kind: 'status', id: 'chat-error:err-1', createdAt: '2026-10-06T08:04:00Z', tone: 'danger', code: 'send_failed', text: 'x', chatError: true }
    const run: StatusActivity = { kind: 'status', id: 'local-status-run:a:r:result', createdAt: null, tone: 'warning', code: 'run_no_reply', text: null }
    const merged = replaceServerActivities([local, run], [{ ...local, text: 'server words' }])
    expect(merged.filter((a) => a.id === local.id)).toEqual([{ ...local, text: 'server words' }])
    expect(merged).toContainEqual(run)
  })

  it('other notices stay notices (settings, chat creation)', async () => {
    const { session, once } = setup()
    await session.setScope(SCOPE)
    await settle()
    once('saveChatSettings', async () => { throw conversationRequestError(500, 'nope') })
    await session.saveSettings({ send_action: 'none' })
    expect(session.state.notice).toMatchObject({ code: 'settings_failed' })
    expect(errorLines(session)).toEqual([])
  })

  it('a result line without a finish time is placed by its start, not pinned under every later turn', async () => {
    const run: AiRunState = { runId: 'r1', status: 'finished', endReason: 'all_providers_failed', docRef: A, actionScope: 'chat',
      finishedAt: null, startedAt: '2026-10-06T08:02:30Z', failure: { cause: null, message: null, workdir: null, detail: 'remote_agent_no_response: not_claimed' } }
    const { session, data } = setup({ runDetails: { r1: run } })
    data.activities[A] = [{ kind: 'command', id: 'k1', runId: 'r1', createdAt: null, command: 'x', state: 'cancelled',
      anchor: { seq: 1, position: 'after', state: 'run_start' } } as CommandRequestActivity]
    await session.setScope(SCOPE)
    await settle(2)
    const keys = session.timeline.value.map((item) => item.key)
    const at = keys.indexOf('status:local-status-run:p.m.0001.0002-CH:r1:result')
    expect(at).toBeGreaterThan(-1)
    // turn:2 (08:03) was said after the run started (08:02:30), so the result line sits above it.
    expect(at).toBeLessThan(keys.indexOf('turn:2'))
  })

  it('redacts credential-looking words', () => {
    expect(redactChatError('401 Bearer *** token=*** ok')).toBe('401 Bearer *** token=*** ok')
  })

  it('masks secrets the same way the server record does, and masking twice changes nothing', () => {
    const cases: Array<[string, string]> = [
      ['401 Authorization: Bearer abc.def', '401 Authorization: Bearer ***'],
      ['Authorization: abc.def', 'Authorization: ***'],
      ['FLOWGATE_TOKEN=xyz MY_API_KEY: k1 password=***', 'FLOWGATE_TOKEN=*** MY_API_KEY: *** password=***'],
      ['Bearer abc.def token=xyz', 'Bearer *** token=***'],
    ]
    for (const [raw, masked] of cases) {
      expect(redactChatError(raw)).toBe(masked)
      expect(redactChatError(masked)).toBe(masked)
    }
  })
})
