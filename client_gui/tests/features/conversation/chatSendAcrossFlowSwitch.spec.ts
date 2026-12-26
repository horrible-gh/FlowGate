import { describe, expect, it } from 'vitest'
import { ConversationPanel } from '@/features/conversation'
import { createConversationSession, SEND_RETRY_MAX } from '@/features/conversation/conversationSession'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import {
  A1,
  B_TURNS,
  FLOW_A,
  FLOW_B,
  chatErrors,
  createFlowSwitchServer,
  expectFlowBUntouched,
  readTurns,
  setupFlowSwitch,
} from '@testkit/seed/features/conversation/flowSwitchServer'
import { mountApp } from '@testkit/mount/mountApp'
import { serveIdlePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// A message whose send started belongs to the Flow and chat it was written in: switching Flow right after pressing send
// neither drops it nor sends it elsewhere. A first message of a new chat goes to the chat its create made, even when the
// screen moved on; a send failure off screen is kept for its chat, and its retry reuses the idempotency key.

describe('an open chat: the POST has started when the Flow changes', () => {
  it('a successful send is stored once in Flow A, Flow B stays untouched, and Flow A shows it on return', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    expect(x.session.state.activeChatId).toBe(A1)
    const answer = deferred()
    x.steps.push({ gate: answer.promise })
    const sending = x.start.send('보낸 직후 이동')
    await settle()
    expect(x.posts()).toEqual([{ chatId: A1, key: expect.any(String), body: '보낸 직후 이동' }]) // started before any switch
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expectFlowBUntouched(x)
    expect(x.bodies(A1)).toEqual(['A 대화', '보낸 직후 이동'])

    await x.session.setScope(FLOW_A)
    await settle()
    expect(x.session.state.activeChatId).toBe(A1)
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['A 대화', '보낸 직후 이동'])
    expect(x.session.state.pending).toEqual([])
    expect(x.posts()).toHaveLength(1)
  })

  it('a transient failure off screen is replayed there with the same key and ends stored once', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    const answer = deferred()
    x.steps.push({ gate: answer.promise, outcome: 503 })
    const sending = x.start.send('재시도 필요')
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expectFlowBUntouched(x)
    const posts = x.posts()
    expect(posts).toHaveLength(2)
    expect(posts.every((p) => p.chatId === A1 && p.key === posts[0].key)).toBe(true)
    expect(x.bodies(A1)).toEqual(['A 대화', '재시도 필요'])
    expect(x.argsOf('recordChatError')).toHaveLength(0)
  })

  it('a stored turn whose answer was lost is not stored twice by its replay', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    const answer = deferred()
    x.steps.push({ gate: answer.promise, outcome: 'lost' })
    const sending = x.start.send('응답 유실')
    await x.session.setScope(FLOW_B)
    answer.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(new Set(x.posts().map((p) => p.key)).size).toBe(1)
    expect(x.bodies(A1)).toEqual(['A 대화', '응답 유실'])
  })

  it('a failed send is kept for Flow A, shown on return, and its retry reuses the key so the server stores one turn', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    const answer = deferred()
    x.steps.push({ gate: answer.promise, outcome: 503 })
    for (let i = 0; i < SEND_RETRY_MAX; i++) x.steps.push({ outcome: 503 })
    const sending = x.start.send('실패할 메시지')
    await x.session.setScope(FLOW_B)
    await settle()
    answer.resolve()
    expect(await sending).toBe(false)
    await settle()
    // Nothing of it on B; the server was really asked (every replay) and really refused.
    expectFlowBUntouched(x)
    expect(chatErrors(x)).toEqual([])
    const posts = x.posts()
    expect(posts).toHaveLength(SEND_RETRY_MAX + 1)
    expect(posts.every((p) => p.chatId === A1 && p.key === posts[0].key)).toBe(true)
    expect(x.bodies(A1)).toEqual(['A 대화'])
    expect(x.argsOf('recordChatError')).toContainEqual([A1, expect.objectContaining({ code: 'send_failed' })])

    await x.session.setScope(FLOW_A)
    await settle()
    expect(x.session.state.activeChatId).toBe(A1)
    expect(x.session.state.pending).toMatchObject([{ body: '실패할 메시지', failed: true, idempotencyKey: posts[0].key }])
    expect(chatErrors(x)).toHaveLength(1)

    expect(await x.start.retry(x.session.state.pending[0].localId)).toBe(true)
    await settle()
    expect(x.posts().at(-1)).toEqual({ chatId: A1, key: posts[0].key, body: '실패할 메시지' })
    expect(x.session.state.pending).toEqual([])
    expect(x.bodies(A1)).toEqual(['A 대화', '실패할 메시지'])
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['A 대화', '실패할 메시지'])
  })

  it('the recorded failure survives a reload: a new session on Flow A shows it', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    const answer = deferred()
    x.steps.push({ gate: answer.promise, outcome: 500 })
    for (let i = 0; i < SEND_RETRY_MAX; i++) x.steps.push({ outcome: 500 })
    const sending = x.start.send('실패')
    await x.session.setScope(FLOW_B)
    answer.resolve()
    expect(await sending).toBe(false)
    await settle()
    x.session.dispose()
    const fresh = createConversationSession({ source: x.source, sleep: async () => undefined })
    await fresh.setScope(FLOW_A)
    await settle()
    expect(fresh.state.activeChatId).toBe(A1)
    expect(fresh.state.activities.filter((a) => a.kind === 'status' && a.code === 'send_failed')).toHaveLength(1)
    fresh.dispose()
  })
})

describe('a new chat: the Flow changes before its first POST starts', () => {
  it('the chat made during the create gets the message, and Flow B stays open and untouched', async () => {
    const x = await setupFlowSwitch()
    expect(x.start.isDraft.value).toBe(true)
    const create = deferred()
    x.creates.push(create.promise)
    const sending = x.start.send('첫 메시지')
    await settle()
    expect(x.argsOf('postTurn')).toHaveLength(0)
    await x.session.setScope(FLOW_B)
    await settle()
    create.resolve()
    expect(await sending).toBe(true)
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(x.posts()).toEqual([{ chatId: made, key: expect.any(String), body: '첫 메시지' }])
    expect(x.bodies(made)).toEqual(['첫 메시지'])
    expectFlowBUntouched(x)
    expect(x.session.state.notice).toBeNull()

    await x.session.setScope(FLOW_A)
    await settle()
    expect(x.session.state.activeChatId).toBe(made)
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['첫 메시지'])
    expect(x.session.state.pending).toEqual([])
    expect(x.chatsOf[FLOW_A.groupId]).toHaveLength(1) // one chat, no empty leftover
  })

  it('the message still goes to the new chat while its history loads, and never to Flow B', async () => {
    const x = await setupFlowSwitch()
    const history = deferred()
    x.once('fetchTurns', async (chatId, query) => {
      await history.promise
      return readTurns(x.data, chatId, query)
    })
    const sending = x.start.send('로딩 중 이동')
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(x.session.state.activeChatId).toBe(made) // opening
    expect(x.argsOf('postTurn')).toHaveLength(0)
    await x.session.setScope(FLOW_B)
    await settle()
    history.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.posts()).toEqual([{ chatId: made, key: expect.any(String), body: '로딩 중 이동' }])
    expect(x.bodies(made)).toEqual(['로딩 중 이동'])
    expectFlowBUntouched(x)
  })

  it('another chat picked in the same Flow during the create: the message goes to the new chat, not the open one', async () => {
    const x = await setupFlowSwitch({ aChats: true })
    x.start.startNew()
    const create = deferred()
    x.creates.push(create.promise)
    const sending = x.start.send('새 채팅 첫 메시지')
    await settle()
    await x.session.selectChat(A1)
    create.resolve()
    expect(await sending).toBe(true)
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(made).not.toBe(A1)
    expect(x.posts()).toEqual([{ chatId: made, key: expect.any(String), body: '새 채팅 첫 메시지' }])
    expect(x.bodies(A1)).toEqual(['A 대화'])
    expect(x.session.state.activeChatId).toBe(A1)
    expect(x.session.state.turns.map((t) => t.body)).toEqual(['A 대화'])
    expect(x.session.state.pending).toEqual([])
    // The Flow shown is the chat's own: its list is read again and shows the new chat.
    expect(x.session.state.chats.map((c) => c.id)).toContain(made)
  })

  it('a return to Flow A before the create answers makes the chat once, gives it the message, and lists it', async () => {
    const x = await setupFlowSwitch()
    const create = deferred()
    x.creates.push(create.promise)
    const sending = x.start.send('왕복')
    await settle()
    await x.session.setScope(FLOW_B)
    await settle()
    await x.session.setScope(FLOW_A)
    await settle()
    create.resolve()
    expect(await sending).toBe(true)
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(x.chatsOf[FLOW_A.groupId]).toHaveLength(1)
    expect(x.posts()).toEqual([{ chatId: made, key: expect.any(String), body: '왕복' }])
    expect(x.bodies(made)).toEqual(['왕복'])
    expect(x.session.state.chats.map((c) => c.id)).toEqual([made])
  })

  it('a failure off screen leaves a failed bubble with retry on the new chat when back in Flow A, and the retry reuses the key', async () => {
    const x = await setupFlowSwitch()
    const create = deferred()
    x.creates.push(create.promise)
    for (let i = 0; i <= SEND_RETRY_MAX; i++) x.steps.push({ outcome: 503 })
    const sending = x.start.send('실패한 첫 메시지')
    await settle()
    await x.session.setScope(FLOW_B)
    await settle()
    create.resolve()
    expect(await sending).toBe(false)
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expectFlowBUntouched(x)
    const posts = x.posts()
    expect(posts).toHaveLength(SEND_RETRY_MAX + 1)
    expect(posts.every((p) => p.chatId === made && p.key === posts[0].key)).toBe(true)
    expect(x.bodies(made)).toEqual([])
    expect(x.argsOf('recordChatError')).toContainEqual([made, expect.objectContaining({ code: 'send_failed' })])

    await x.session.setScope(FLOW_A)
    await settle()
    expect(x.session.state.activeChatId).toBe(made)
    expect(x.session.state.pending).toMatchObject([{ body: '실패한 첫 메시지', failed: true, idempotencyKey: posts[0].key }])
    expect(chatErrors(x)).toHaveLength(1)
    expect(await x.start.retry(x.session.state.pending[0].localId)).toBe(true)
    await settle()
    expect(x.posts().at(-1)).toEqual({ chatId: made, key: posts[0].key, body: '실패한 첫 메시지' })
    expect(x.bodies(made)).toEqual(['실패한 첫 메시지'])
    expect(x.session.state.pending).toEqual([])
  })

  it('a create that fails after the move sends nothing anywhere', async () => {
    const x = await setupFlowSwitch()
    const create = deferred()
    x.creates.push(create.promise.then(() => { throw conversationRequestError(500) }))
    const sending = x.start.send('생성 실패')
    await settle()
    await x.session.setScope(FLOW_B)
    create.resolve()
    expect(await sending).toBe(false)
    await settle()
    expect(x.argsOf('postTurn')).toHaveLength(0)
    expectFlowBUntouched(x)
    expect(x.session.state.notice).toBeNull()
  })
})

describe('ConversationPanel: send in Flow A, move to Flow B at once, come back', () => {
  it('the first message of a new chat is stored in Flow A, shown there, and its draft is cleared', async () => {
    const x = createFlowSwitchServer()
    const create = deferred()
    x.creates.push(create.promise)
    serveIdlePanelRoutes()
    const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: FLOW_A.groupId, source: x.source } })
    const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)
    await settle()
    await find('conv-input').setValue('패널에서 보낸 메시지')
    await find('conv-composer').trigger('submit')
    await settle()
    await wrapper.setProps({ groupId: FLOW_B.groupId })
    await settle()
    create.resolve()
    await settle()
    const made = x.chatsOf[FLOW_A.groupId][0].id
    expect(x.posts()).toEqual([{ chatId: made, key: expect.any(String), body: '패널에서 보낸 메시지' }])
    expect(wrapper.findAll('[data-test="tl-message"]').map((m) => m.find('.tl-text').text())).toEqual(B_TURNS)

    await wrapper.setProps({ groupId: FLOW_A.groupId })
    await settle()
    expect(wrapper.findAll('[data-test="tl-message"]').map((m) => m.find('.tl-text').text())).toEqual(['패널에서 보낸 메시지'])
    expect((find('conv-input').element as HTMLTextAreaElement).value).toBe('')
    const kept = Array.from({ length: localStorage.length }, (_, i) => localStorage.getItem(localStorage.key(i)!))
    expect(kept).not.toContain('패널에서 보낸 메시지')
    expect(x.posts()).toHaveLength(1)
  })

  it.each([['Flow B', false], ['Flow A again, on the draft it was sent from', true]])(
    'a first message that fails while the screen is on %s stays with its chat: [+] is blank', async (_case, back) => {
      const x = createFlowSwitchServer()
      const create = deferred()
      x.creates.push(create.promise)
      x.steps.push({ outcome: 422 })
      serveIdlePanelRoutes()
      const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: FLOW_A.groupId, source: x.source } })
      const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)
      const input = () => (find('conv-input').element as HTMLTextAreaElement).value
      await settle()
      await find('conv-input').setValue('left behind')
      await find('conv-composer').trigger('submit')
      await settle()
      await wrapper.setProps({ groupId: FLOW_B.groupId })
      await settle()
      if (back) await wrapper.setProps({ groupId: FLOW_A.groupId })
      await settle()
      create.resolve()
      await settle()
      expect(x.posts()).toHaveLength(1)
      if (!back) await wrapper.setProps({ groupId: FLOW_A.groupId })
      await settle()
      expect(input()).toBe('')
      await find('conv-new-btn').trigger('click')
      await settle()
      expect(input()).toBe('')
      // The chat it went to still shows it, failed.
      await find('conv-list-btn').trigger('click')
      await wrapper.findAll('[data-test="conv-list-item"]')[0].trigger('click')
      await settle()
      expect(wrapper.findAll('[data-test="tl-message"]').map((m) => m.find('.tl-text').text())).toEqual(['left behind'])
      expect(find('tl-retry').exists()).toBe(true)
    })
})
