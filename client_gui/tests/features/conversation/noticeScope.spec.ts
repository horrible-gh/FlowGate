import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import i18n from '@shared/i18n'
import { ConversationPanel } from '@/features/conversation'
import { ConversationRequestError } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ChatSummary, ConversationTurn } from '@/features/conversation/types'
import {
  conversationRequestError, conversationTurn as turn, createConversationSourceFake,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { servePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'

// A notice line belongs to the Flow and the chat (or the draft) it was raised for: a create failure of one Flow must not
// stay on top of another Flow's open chat, and a late answer of the previous Flow must not raise one there.
const FLOW_A = { projectId: 'p', groupId: 'p.m.0001' } // no chat yet
const FLOW_B = { projectId: 'p', groupId: 'p.m.0002' } // one chat with history
const B1 = 'p.m.0002.0002-CH'
const B2 = 'p.m.0002.0003-CH'

beforeEach(() => {
  fakeClock()
  localStorage.clear()
})

/** A fake server with one chat list per Flow (the shared fake would list the same chats everywhere). */
function twoFlows() {
  const chatsOf: Record<string, ChatSummary[]> = {
    [FLOW_A.groupId]: [],
    [FLOW_B.groupId]: [
      { id: B1, title: '조사 완료 후 다음 단계 논의', updatedAt: '2026-11-05T04:00:00Z' },
      { id: B2, title: '다른 채팅', updatedAt: '2026-11-05T03:00:00Z' },
    ],
  }
  const turns: Record<string, ConversationTurn[]> = {
    [B1]: [turn(1, 'user', '조사 완료 후 다음 단계 논의'), turn(2, 'ai', '네')],
    [B2]: [turn(1, 'user', '다른 채팅')],
  }
  let made = 0
  const fake = createConversationSourceFake({ turns }, {
    listChats: async (scope: { groupId: string }) => (chatsOf[scope.groupId] ?? []).map((c) => ({ ...c })),
    createChat: async (scope: { groupId: string }, title: string) => {
      made += 1
      const chat = { id: `${scope.groupId}.00${10 + made}-CH`, title, updatedAt: '2026-11-05T05:00:00Z' }
      chatsOf[scope.groupId].unshift(chat)
      turns[chat.id] = []
      return { ...chat }
    },
  })
  return { ...fake, chatsOf, countOf: (method: string) => fake.calls.filter((call) => call.method === method).length,
    callsOf: (method: string) => fake.calls.filter((call) => call.method === method).map((call) => call.args) }
}

async function setup() {
  const fake = twoFlows()
  const session = createConversationSession({ source: fake.source })
  onTestFinished(() => session.dispose())
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
  await session.setScope(FLOW_A)
  await settle(6)
  return { ...fake, session, start }
}

async function mountPanel(source: ConversationSource, groupId: string): Promise<VueWrapper> {
  resetCapabilities()
  servePanelRoutes()
  const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId, source } })
  await settle(6)
  return wrapper
}

describe('a notice stays with its Flow', () => {
  it('a create failure in Flow A is not shown on Flow B, nor after coming back, and A then creates normally', async () => {
    const rig = await setup()
    expect(rig.start.isDraft.value).toBe(true)
    rig.once('createChat', () => Promise.reject(conversationRequestError(500, 'Internal Server Error')))
    expect(await rig.start.send('첫 메시지')).toBe(false)
    expect(rig.session.state.notice?.code).toBe('create_failed')

    await rig.session.setScope(FLOW_B)
    await settle(6)
    expect(rig.session.state.notice).toBeNull()
    expect(rig.session.state.activeChatId).toBe(B1)
    expect(rig.session.state.turns.map((t) => t.body)).toEqual(['조사 완료 후 다음 단계 논의', '네'])

    await rig.session.setScope(FLOW_A)
    await settle(6)
    expect(rig.session.state.notice).toBeNull()
    expect(rig.start.isDraft.value).toBe(true)

    expect(await rig.start.send('첫 메시지')).toBe(true)
    await settle(6)
    const created = rig.chatsOf[FLOW_A.groupId][0].id
    expect(rig.session.state.activeChatId).toBe(created)
    expect(rig.data.turns[created].map((t) => t.body)).toEqual(['첫 메시지'])
    expect(rig.session.state.notice).toBeNull()
    expect(rig.countOf('postTurn')).toBe(1) // the first message is stored once
    expect(rig.chatsOf[FLOW_B.groupId].map((c) => c.id)).toEqual([B1, B2]) // Flow B untouched
  })

  it('in the same Flow a failure stays while its draft is open and goes with the next success', async () => {
    const rig = await setup()
    rig.once('createChat', () => Promise.reject(conversationRequestError(500)))
    rig.once('createChat', () => Promise.reject(conversationRequestError(503)))
    await rig.start.send('hello')
    const first = rig.session.state.notice
    expect(first?.code).toBe('create_failed')
    await rig.start.send('hello')
    expect(rig.session.state.notice?.code).toBe('create_failed')
    expect(rig.session.state.notice?.id).not.toBe(first?.id) // the newest failure is the one shown
    expect(rig.start.isDraft.value).toBe(true)
    expect(await rig.start.send('hello')).toBe(true)
    await settle(6)
    expect(rig.session.state.notice).toBeNull()
  })

  it('picking an existing chat of the same Flow clears a draft failure; reopening the same chat keeps its own', async () => {
    const rig = await setup()
    await rig.session.setScope(FLOW_B)
    await settle(6)
    rig.start.startNew()
    rig.once('createChat', () => Promise.reject(conversationRequestError(500)))
    await rig.start.send('new one')
    expect(rig.session.state.notice?.code).toBe('create_failed')
    await rig.session.selectChat(B1)
    await settle(6)
    expect(rig.session.state.notice).toBeNull()

    // B: a send failure is a line of the chat's own history, not a notice: it stays with the
    // chat (also when it is opened again) and a new draft does not show it.
    rig.once('postTurn', () => Promise.reject(conversationRequestError(422, 'nope')))
    expect(await rig.session.send('again')).toBe(false)
    expect(rig.session.state.notice).toBeNull()
    const sendErrors = () => rig.session.state.activities.filter((a) => a.kind === 'status' && a.code === 'send_failed')
    expect(sendErrors()).toHaveLength(1)
    await rig.session.selectChat(B1) // same chat, already open: no reload
    expect(sendErrors()).toHaveLength(1)
    rig.start.startNew()
    expect(rig.session.state.notice).toBeNull()
    expect(sendErrors()).toHaveLength(0)
  })
})

describe('late answers of a previous Flow or chat (scopeGen / chatGen races)', () => {
  it('a slow create of Flow A that fails after the move to Flow B touches nothing of B', async () => {
    const rig = await setup()
    const slow = deferred<never>()
    rig.once('createChat', () => slow.promise)
    const sending = rig.start.send('first')
    await settle(6)
    await rig.session.setScope(FLOW_B)
    await settle(6)
    slow.reject(conversationRequestError(500, 'Internal Server Error'))
    expect(await sending).toBe(false)
    await settle(6)
    expect(rig.session.state.notice).toBeNull()
    expect(rig.session.state.scope).toEqual(FLOW_B)
    expect(rig.session.state.chats.map((c) => c.id)).toEqual([B1, B2])
    expect(rig.session.state.activeChatId).toBe(B1)
    expect(rig.session.state.turns).toHaveLength(2)
  })

  it('a slow create of Flow A that succeeds after the move opens nothing in B and sends only to the chat made in A', async () => {
    const rig = await setup()
    const slow = deferred<ChatSummary>()
    rig.once('createChat', () => slow.promise)
    const sending = rig.start.send('first')
    await settle(6)
    await rig.session.setScope(FLOW_B)
    await settle(6)
    slow.resolve({ id: 'p.m.0001.0099-CH', title: '새 대화', updatedAt: '2026-11-05T05:00:00Z' })
    // the message whose send started is delivered to the chat its create made (off screen).
    expect(await sending).toBe(true)
    await settle(6)
    expect(rig.session.state.chats.map((c) => c.id)).toEqual([B1, B2])
    expect(rig.session.state.activeChatId).toBe(B1)
    expect(rig.session.state.notice).toBeNull()
    expect(rig.countOf('postTurn')).toBe(1)
    expect(rig.callsOf('postTurn')).toContainEqual(['p.m.0001.0099-CH', expect.objectContaining({ body: 'first' })])
  })

  it('a slow draft create that fails after an existing chat was picked raises nothing on that chat', async () => {
    const rig = await setup()
    await rig.session.setScope(FLOW_B)
    await settle(6)
    rig.start.startNew()
    const slow = deferred<never>()
    rig.once('createChat', () => slow.promise)
    const sending = rig.start.send('draft text')
    await settle(6)
    await rig.session.selectChat(B2)
    slow.reject(conversationRequestError(500))
    expect(await sending).toBe(false)
    await settle(6)
    expect(rig.session.state.activeChatId).toBe(B2)
    expect(rig.session.state.notice).toBeNull()
  })

  it('late rename and mention failures of the previous chat or Flow stay silent; a current one still shows', async () => {
    const rig = await setup()
    await rig.session.setScope(FLOW_B)
    await settle(6)

    const rename = deferred<never>()
    rig.once('renameChat', () => rename.promise)
    const renaming = rig.session.renameActiveChat('새 이름')
    await rig.session.selectChat(B2)
    rename.reject(conversationRequestError(500))
    expect(await renaming).toBe(false)
    expect(rig.session.state.notice).toBeNull()

    const mention = deferred<never>()
    rig.once('issueChatMention', () => mention.promise)
    const issuing = rig.session.issueMention()
    await rig.session.setScope(FLOW_A)
    mention.reject(conversationRequestError(500))
    expect(await issuing).toBeNull()
    await settle(6)
    expect(rig.session.state.notice).toBeNull()

    await rig.session.setScope(FLOW_B)
    await settle(6)
    rig.once('renameChat', () => Promise.reject(conversationRequestError(500)))
    expect(await rig.session.renameActiveChat('다른 이름')).toBe(false)
    expect(rig.session.state.notice?.code).toBe('rename_failed') // a failure on screen is not hidden
  })
})

describe('ConversationPanel: Flow switch and reload (F5)', () => {
  it('A fails → B shows its chat without the banner → back to A creates the chat → a remount starts clean', async () => {
    const fake = twoFlows()
    fake.once('createChat', () => Promise.reject(conversationRequestError(500, 'Internal Server Error')))
    const panel = await mountPanel(fake.source, FLOW_A.groupId)
    const find = (wrapper: VueWrapper, sel: string) => wrapper.find(`[data-test="${sel}"]`)
    await find(panel, 'conv-input').setValue('첫 메시지')
    await find(panel, 'conv-composer').trigger('submit')
    await settle(6)
    expect(find(panel, 'conv-notice').exists()).toBe(true)
    expect(find(panel, 'conv-notice').text()).toContain(i18n.global.t('gui.conversation.notice.create_failed'))

    await panel.setProps({ groupId: FLOW_B.groupId })
    await settle(6)
    expect(find(panel, 'conv-notice').exists()).toBe(false)
    expect(panel.findAll('[data-test="tl-message"]').map((m) => m.find('.tl-text').text())).toEqual(['조사 완료 후 다음 단계 논의', '네'])

    await panel.setProps({ groupId: FLOW_A.groupId })
    await settle(6)
    expect(find(panel, 'conv-notice').exists()).toBe(false)
    await find(panel, 'conv-input').setValue('첫 메시지')
    await find(panel, 'conv-composer').trigger('submit')
    await settle(6)
    const created = fake.chatsOf[FLOW_A.groupId][0].id
    expect(fake.data.turns[created].map((t) => t.body)).toEqual(['첫 메시지'])
    expect(panel.findAll('[data-test="tl-message"]').map((m) => m.find('.tl-text').text())).toEqual(['첫 메시지'])
    expect(find(panel, 'conv-notice').exists()).toBe(false)

    // F5: a new panel (new session) on Flow B shows no notice from before the reload.
    panel.unmount()
    const reloaded = await mountPanel(fake.source, FLOW_B.groupId)
    expect(find(reloaded, 'conv-notice').exists()).toBe(false)
    expect(reloaded.findAll('[data-test="tl-message"]')).toHaveLength(2)
  })
})

describe('a chat create without an answer', () => {
  it('reads the Flow list again, so a chat the server made late shows instead of a second one being made', async () => {
    const rig = await setup()
    rig.once('createChat', async (scope: { groupId: string }, title: string) => {
      // The server stores the chat but the answer never arrives (stg: committed ~2 min later, the GUI gave up at 30 s).
      rig.chatsOf[scope.groupId].unshift({ id: 'p.m.0001.0002-CH', title, updatedAt: '2026-11-05T05:55:55Z' })
      throw new ConversationRequestError('timeout of 30000ms exceeded', null, null)
    })
    const listed = rig.countOf('listChats')
    expect(await rig.start.send('첫 메시지')).toBe(false)
    await settle(6)
    expect(rig.session.state.notice?.code).toBe('create_failed')
    expect(rig.countOf('listChats')).toBe(listed + 1)
    expect(rig.session.state.chats.map((c) => c.id)).toEqual(['p.m.0001.0002-CH'])
    expect(rig.countOf('postTurn')).toBe(0) // nothing is sent to a chat the user did not see made
  })

  it('a refused create (the server answered) does not read the list again', async () => {
    const rig = await setup()
    rig.once('createChat', () => Promise.reject(conversationRequestError(500)))
    const listed = rig.countOf('listChats')
    await rig.start.send('첫 메시지')
    await settle(6)
    expect(rig.countOf('listChats')).toBe(listed)
  })
})
