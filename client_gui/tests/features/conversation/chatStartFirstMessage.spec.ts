import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { ConversationPanel } from '@/features/conversation'
import { outboxStorageKey } from '@/features/conversation/conversationSession'
import { draftUserId } from '@/features/conversation/drafts'
import { mountApp } from '@testkit/mount/mountApp'
import { serveIdlePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { EMPTY_PAGE, SEND_SCOPE, setupSend, signInAs, storedSends } from '@testkit/seed/features/conversation/sendFlowSetup'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The first message of a new chat shows at once (sending) from the press of send, through the chat's create and
// opening to the POST, as one message with one idempotency key.
type NewChat = { id: string; title: string; updatedAt: null }

beforeEach(() => signInAs('alice'))

describe('the first message shows from the press of send', () => {
  it('is a sending bubble through create and load, handed to the created chat with the same key', async () => {
    const x = await setupSend()
    const create = deferred<NewChat>()
    x.once('createChat', () => create.promise)
    const sending = x.start.send('첫 메시지')
    // Synchronously, before the create answers.
    expect(x.start.phase.value?.phase).toBe('creating')
    expect(x.session.state.pending).toMatchObject([{ body: '첫 메시지', failed: false }])
    expect(x.session.timeline.value).toMatchObject([{ kind: 'message', pending: true, failed: false }])
    const key = x.session.state.pending[0].idempotencyKey
    expect(storedSends()).toMatchObject([{ chatId: null, phase: 'creating', idempotencyKey: key, body: '첫 메시지', groupId: SEND_SCOPE.groupId }])

    const history = deferred<typeof EMPTY_PAGE>()
    x.once('fetchTurns', () => history.promise)
    create.resolve({ id: 'p.m.0001.0010-CH', title: 'new', updatedAt: null })
    await settle()
    expect(x.start.phase.value?.phase).toBe('loading')
    expect(x.session.state.activeChatId).toBe('p.m.0001.0010-CH')
    expect(x.session.state.turnsStatus).toBe('loading')
    expect(x.session.state.pending).toMatchObject([{ idempotencyKey: key, failed: false }])
    expect(storedSends()).toMatchObject([{ chatId: 'p.m.0001.0010-CH', phase: 'loading', idempotencyKey: key }])
    expect(x.posts()).toEqual([])

    history.resolve(EMPTY_PAGE)
    expect(await sending).toBe(true)
    expect(x.posts()).toHaveLength(1)
    expect(x.posts()[0][0]).toBe('p.m.0001.0010-CH')
    expect(x.posts()[0][1]).toMatchObject({ body: '첫 메시지', idempotencyKey: key })
    expect(x.session.state.pending).toEqual([])
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['첫 메시지'])
    expect(storedSends()).toEqual([])
    expect(localStorage.getItem(outboxStorageKey(draftUserId(), 'p'))).toBeNull()
    x.session.dispose()
  })

  it('a failed create leaves the bubble failed; its retry asks for the same chat and sends the same key', async () => {
    const x = await setupSend()
    x.refuse('createChat', 503, 'down')
    expect(await x.start.send('다시')).toBe(false)
    expect(x.start.phase.value).toMatchObject({ phase: 'failed', stage: 'create' })
    const [bubble] = x.session.state.pending
    expect(bubble).toMatchObject({ body: '다시', failed: true })
    expect(x.session.timeline.value).toMatchObject([{ kind: 'message', pending: false, failed: true, localId: bubble.localId }])
    expect(storedSends()).toMatchObject([{ phase: 'failed', chatId: null, idempotencyKey: bubble.idempotencyKey }])
    const intent = x.creates()[0][2].clientRequestId
    expect(await x.start.retry(bubble.localId)).toBe(true)
    expect(x.creates()[1][2].clientRequestId).toBe(intent)
    expect(x.posts()).toHaveLength(1)
    expect(x.posts()[0][1].idempotencyKey).toBe(bubble.idempotencyKey)
    expect(x.session.state.pending).toEqual([])
    expect(storedSends()).toEqual([])
    x.session.dispose()
  })

  it('a composer resubmission of the same text after a failed create is the same message (one bubble, one key)', async () => {
    const x = await setupSend()
    x.refuse('createChat', 503, 'down')
    expect(await x.start.send('같은 글')).toBe(false)
    const [bubble] = x.session.state.pending
    expect(await x.start.send('같은 글')).toBe(true)
    expect(x.posts().map((post) => post[1].idempotencyKey)).toEqual([bubble.idempotencyKey])
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['같은 글'])
    x.session.dispose()
  })

  it('a refused create (403) keeps the failed bubble on screen but not in storage', async () => {
    const x = await setupSend()
    x.refuse('createChat', 403, 'forbidden')
    expect(await x.start.send('권한 없음')).toBe(false)
    expect(x.session.state.pending).toMatchObject([{ body: '권한 없음', failed: true }])
    expect(storedSends()).toEqual([])
    x.session.dispose()
  })

  it('a failed history load leaves the bubble failed in the new chat, nothing posted; after the reload it is sent with its key', async () => {
    const x = await setupSend()
    x.refuse('fetchTurns', 503, 'history')
    expect(await x.start.send('로드 실패')).toBe(false)
    expect(x.start.phase.value).toMatchObject({ phase: 'failed', stage: 'load' })
    expect(x.session.state.turnsStatus).toBe('error')
    const [bubble] = x.session.state.pending
    expect(bubble).toMatchObject({ body: '로드 실패', failed: true })
    expect(x.posts()).toEqual([])
    const chatId = x.session.state.activeChatId!
    expect(storedSends()).toMatchObject([{ chatId, phase: 'failed', idempotencyKey: bubble.idempotencyKey }])
    await x.session.selectChat(chatId)
    expect(x.session.state.turnsStatus).toBe('ready')
    expect(x.session.state.pending).toMatchObject([{ localId: bubble.localId, failed: true }])
    expect(await x.start.retry(bubble.localId)).toBe(true)
    expect(x.posts().map((post) => post[1].idempotencyKey)).toEqual([bubble.idempotencyKey])
    expect(storedSends()).toEqual([])
    x.session.dispose()
  })

  it('sending goes on off screen after a Flow switch during the create, with the key of the bubble', async () => {
    const x = await setupSend()
    const create = deferred<NewChat>()
    x.once('createChat', () => create.promise)
    const sending = x.start.send('이동')
    const key = x.session.state.pending[0].idempotencyKey
    await x.session.setScope({ projectId: 'p', groupId: 'p.m.0002' })
    expect(x.session.state.pending).toEqual([])
    create.resolve({ id: 'p.m.0001.0010-CH', title: 'new', updatedAt: null })
    expect(await sending).toBe(true)
    expect(x.posts()[0][0]).toBe('p.m.0001.0010-CH')
    expect(x.posts()[0][1]).toMatchObject({ idempotencyKey: key, basedOnSeq: 0 })
    expect(storedSends()).toEqual([])
    x.session.dispose()
  })
})

describe('ConversationPanel: the bubble is on screen during create and load', () => {
  it('shows the message with the sending label from the press until the server stored it', async () => {
    const fake = createConversationSourceFake()
    const create = deferred<NewChat>()
    const history = deferred<typeof EMPTY_PAGE>()
    fake.once('createChat', () => create.promise)
    serveIdlePanelRoutes()
    const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: SEND_SCOPE.groupId, source: fake.source } })
    await settle()
    const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)
    const bubbles = () => wrapper.findAll('[data-test="tl-message"]')
    const sendingLabel = i18n.global.t('gui.conversation.message.sending')
    await find('conv-input').setValue('패널 첫 메시지')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(bubbles()).toHaveLength(1)
    expect(bubbles()[0].find('.tl-text').text()).toBe('패널 첫 메시지')
    expect(bubbles()[0].classes()).toContain('is-pending')
    expect(bubbles()[0].find('.tl-time').text()).toBe(sendingLabel)

    fake.once('fetchTurns', () => history.promise)
    create.resolve({ id: 'p.m.0001.0010-CH', title: 'new', updatedAt: null })
    await settle()
    expect(find('conv-log-loading').exists()).toBe(true)
    expect(bubbles()).toHaveLength(1)
    expect(bubbles()[0].find('.tl-time').text()).toBe(sendingLabel)

    history.resolve(EMPTY_PAGE)
    await settle()
    expect(bubbles()).toHaveLength(1)
    expect(bubbles()[0].classes()).not.toContain('is-pending')
    expect(fake.calls.filter((call) => call.method === 'postTurn')).toHaveLength(1)
  })
})
