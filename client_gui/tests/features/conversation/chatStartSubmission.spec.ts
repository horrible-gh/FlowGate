import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { createSubmissionTrace, traceRecord } from '@/features/conversation/submissionTrace'
import { draftUserId, type DraftSendSnapshot } from '@/features/conversation/drafts'
import type { PostTurnInput } from '@/features/conversation/api'
import { conversationRequestError, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The first submission of a new chat: creating, loading history and posting, with one replay key per message.
const scope = { projectId: 'p', groupId: 'p.m.0001' }

async function setup() {
  const fake = createConversationSourceFake()
  const session = createConversationSession({ source: fake.source })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'new' })
  await session.setScope(scope)
  const posts = () => fake.calls.filter((call) => call.method === 'postTurn').map((call) => call.args as [string, PostTurnInput])
  const refuse = (method: 'postTurn' | 'createChat' | 'fetchTurns', status: number, message: string) =>
    fake.once(method, async () => { throw conversationRequestError(status, message) })
  return { ...fake, session, start, posts, refuse }
}

function snapshot(start: ReturnType<typeof createChatStart>, chatId: string | null, body = 'keep', revision = 1): DraftSendSnapshot {
  return { owner: { ...scope, userId: draftUserId(), intentId: start.draftIntentId.value!, chatId }, body, revision }
}

describe('first submission boundary', () => {
  it('sets creating synchronously and sends before a delayed list response', async () => {
    const { once, session, start, posts } = await setup()
    const create = deferred<{ id: string; title: string; updatedAt: null }>()
    const list = deferred<[]>()
    once('createChat', () => create.promise)
    once('listChats', () => list.promise)
    const sending = start.send('one')
    expect(start.phase.value?.phase).toBe('creating')
    expect(await start.send('one')).toBe(false)
    create.resolve({ id: 'p.m.0001.0010-CH', title: 'new', updatedAt: null })
    expect(await sending).toBe(true)
    expect(posts()).toHaveLength(1)
    list.resolve([])
    await settle()
    expect(session.state.chats.some((c) => c.id === 'p.m.0001.0010-CH')).toBe(true)
    session.dispose()
  })

  it('shows history failure as load and never posts with an unknown head', async () => {
    const { session, start, posts, refuse } = await setup()
    refuse('fetchTurns', 503, 'history')
    expect(await start.send('keep')).toBe(false)
    expect(start.phase.value).toMatchObject({ phase: 'failed', stage: 'load' })
    expect(posts()).toEqual([])
    expect(session.state.activeChatId).not.toBeNull()
    session.dispose()
  })

  it('keeps the replay key for both composer resubmission and bubble retry', async () => {
    const { session, start, posts, refuse } = await setup()
    refuse('postTurn', 422, 'send')
    const original = snapshot(start, null)
    expect(await start.send('keep', original)).toBe(false)
    const item = session.state.pending[0]!
    expect(await start.retry(item.localId)).toBe(true)
    const posted = posts().length
    expect(await start.send('keep', { ...original, owner: { ...original.owner, chatId: session.state.activeChatId } })).toBe(true)
    expect(posts().length).toBe(posted)
    expect(posts()[1][1].idempotencyKey).toBe(item.idempotencyKey)
    session.dispose()
  })

  it('finishes an unsent continuation in its own chat after a Flow switch', async () => {
    const { once, session, start, posts } = await setup()
    const history = deferred<unknown>()
    once('fetchTurns', () => history.promise)
    const sending = start.send('A')
    await settle()
    expect(start.phase.value?.phase).toBe('loading')
    await session.setScope({ projectId: 'p', groupId: 'p.m.0002' })
    history.resolve({ turns: [], headSeq: 0, participants: [], nextAfterSeq: null, prevBeforeSeq: null })
    expect(await sending).toBe(true)
    expect(posts()).toHaveLength(1)
    expect(posts()[0][0]).toBe('p.m.0001.0010-CH')
    expect(posts()[0][1]).toMatchObject({ body: 'A', basedOnSeq: 0 })
    expect(start.phase.value).toBeNull()
    session.dispose()
  })

  it('posts newly retyped identical text after a successful bubble retry', async () => {
    const { session, start, posts, refuse } = await setup()
    refuse('postTurn', 422, 'send')
    const original = snapshot(start, null, '계속', 1)
    expect(await start.send('계속', original)).toBe(false)
    const item = session.state.pending[0]!
    expect(await start.retry(item.localId)).toBe(true)
    // Deleting and retyping increments the composer's revision even for equal text.
    const retyped = snapshot(start, session.state.activeChatId, '계속', 3)
    expect(await start.send('계속', retyped)).toBe(true)
    expect(posts()).toHaveLength(3)
    expect(posts()[1][1].idempotencyKey).toBe(item.idempotencyKey)
    expect(posts()[2][1].idempotencyKey).not.toBe(item.idempotencyKey)
    session.dispose()
  })

  it('does not consume a new draft with the same body or a submission without a snapshot', async () => {
    for (const withSnapshot of [false, true]) {
      const { session, start, posts, refuse } = await setup()
      refuse('postTurn', 422, 'send')
      const original = snapshot(start, null)
      expect(await start.send('keep', original)).toBe(false)
      expect(await start.retry(session.state.pending[0]!.localId)).toBe(true)
      const other = snapshot(start, session.state.activeChatId)
      other.owner.intentId += '-new'
      // Session callers without a draft identity must never receive a text-only receipt.
      expect(await session.send('keep', undefined, undefined, withSnapshot ? other : undefined)).toBe(true)
      expect(posts()).toHaveLength(3)
      session.dispose()
    }
  })

  it('acknowledges only the unchanged original draft after reopening a chat', async () => {
    const { session, start, posts, refuse } = await setup()
    refuse('postTurn', 422, 'send')
    const original = snapshot(start, null)
    expect(await start.send('keep', original)).toBe(false)
    const chatId = session.state.activeChatId!
    expect(await start.retry(session.state.pending[0]!.localId)).toBe(true)
    session.startDraft()
    await session.selectChat(chatId)
    expect(await start.send('keep', snapshot(start, chatId))).toBe(true)
    expect(posts()).toHaveLength(2)
    expect(await start.send('keep', snapshot(start, chatId, 'keep', 3))).toBe(true)
    expect(posts()).toHaveLength(3)
    session.dispose()
  })

  it('clears failed_load after a successful history reload without another send', async () => {
    const { session, start, posts, refuse } = await setup()
    refuse('fetchTurns', 503, 'history')
    expect(await start.send('keep')).toBe(false)
    expect(start.phase.value).toMatchObject({ phase: 'failed', stage: 'load' })
    refuse('fetchTurns', 503, 'history again')
    await session.selectChat(session.state.activeChatId!)
    expect(start.phase.value).toMatchObject({ phase: 'failed', stage: 'load' })
    await session.selectChat(session.state.activeChatId!)
    expect(session.state.turnsStatus).toBe('ready')
    expect(start.phase.value).toBeNull()
    expect(posts()).toEqual([])
    session.dispose()
  })

  it('discards settled create and load failures across a Flow round trip', async () => {
    for (const stage of ['create', 'load'] as const) {
      const { session, start, posts, refuse } = await setup()
      if (stage === 'create') refuse('createChat', 422, 'create')
      else refuse('fetchTurns', 503, 'history')
      expect(await start.send('keep')).toBe(false)
      expect(start.phase.value).toMatchObject({ phase: 'failed', stage })
      await session.setScope({ projectId: 'p', groupId: 'p.m.0002' })
      expect(start.phase.value).toBeNull()
      await session.setScope(scope)
      expect(start.phase.value).toBeNull()
      expect(posts()).toEqual([])
      session.dispose()
    }
  })

  it('uses a pure fixed-field timing record and absorbs diagnostic sink failure', () => {
    const record = traceRecord('ct-test', 'turn_end', 2, 3, 5, { attempt: 2 })
    expect(record).toMatchObject({ ms: 3, deltaMs: 2, attempt: 2 })
    expect(traceRecord('Authorization secret', 'turn_end', 0, 0, 1).traceId).toBe('ct-invalid')
    expect(() => createSubmissionTrace(() => { throw Error('sink') }).mark('turn_start')).not.toThrow()
  })
})
