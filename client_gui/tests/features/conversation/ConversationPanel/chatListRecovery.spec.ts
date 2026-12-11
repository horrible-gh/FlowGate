import { describe, expect, it } from 'vitest'
import { notifyGetRetry } from '@shared/requestRecovery'
import type { ChatSummary } from '@/features/conversation'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { panelEventHub } from '@testkit/seed/features/conversation/panelEventHub'
import { callsOf, mountPanel, PANEL_FLOW, panelSession } from '@testkit/seed/features/conversation/panelMount'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'

// The Flow's chat list fails on the first read (a dropped connection, a restarted server); no chat is open then.
async function mountWithFailedList() {
  const hub = panelEventHub()
  const panel = await mountPanel({ chats: [{ id: A, title: 'A', updatedAt: null }] }, { subscribeEvents: hub.subscribe }, {},
    (fake) => fake.once('listChats', async () => { throw conversationRequestError(503, 'Service Unavailable') }))
  const session = panelSession(panel.wrapper)
  expect(session.state.chatsStatus).toBe('error')
  const listReads = () => callsOf(panel.calls, 'listChats').length
  expect(listReads()).toBe(1)
  const reconnect = async () => {
    hub.resync()
    await settle()
  }
  return { ...panel, session, hub, listReads, reconnect }
}

describe('the failed chat list recovers by itself', () => {
  it('remembers a recovery signal while the list is loading and merges repeated signals into one retry', async () => {
    const { once, session, listReads, reconnect } = await mountWithFailedList()
    const held = deferred<ChatSummary[]>()
    once('listChats', () => held.promise)
    const loading = session.recoverChatList()
    await reconnect()
    await reconnect()
    expect(listReads()).toBe(2)
    held.reject(conversationRequestError(503, 'unavailable'))
    await loading
    expect(listReads()).toBe(3)
    expect(session.state.chatsStatus).toBe('ready')
  })

  it('consumes the pending recovery even when that one retry also fails', async () => {
    const { once, session, listReads, reconnect } = await mountWithFailedList()
    const held = deferred<ChatSummary[]>()
    once('listChats', () => held.promise)
    once('listChats', async () => { throw conversationRequestError(503, 'still unavailable') })
    const loading = session.recoverChatList()
    await reconnect()
    held.reject(conversationRequestError(503, 'unavailable'))
    await loading
    expect(listReads()).toBe(3)
    expect(session.state.chatsStatus).toBe('error')
  })

  it('does not retry a successful read just because recovery arrived during loading', async () => {
    const { once, session, wrapper, listReads, reconnect } = await mountWithFailedList()
    const held = deferred<ChatSummary[]>()
    once('listChats', () => held.promise)
    const loading = session.recoverChatList()
    await reconnect()
    notifyGetRetry('/api/v1/documents', { project_id: 'other', group_id: 'other', type_code: 'CH' })
    await settle()
    expect(wrapper.text()).not.toContain('다시 연결하는 중')
    notifyGetRetry('/api/v1/documents', { project_id: 'p', group_id: PANEL_FLOW, type_code: 'CH' })
    await settle()
    expect(wrapper.text()).toContain('다시 연결하는 중')
    held.resolve([])
    await loading
    await settle()
    expect(wrapper.text()).not.toContain('다시 연결하는 중')
    expect(listReads()).toBe(2)
    expect(session.state.chatsStatus).toBe('ready')
  })

  it('reads the list again when the event stream reconnects', async () => {
    const { session, hub, listReads, reconnect } = await mountWithFailedList()
    // Subscribed although no chat is open.
    expect(hub.liveCount()).toBeGreaterThan(0)

    await reconnect()

    expect(listReads()).toBe(2)
    expect(session.state.chatsStatus).toBe('ready')
    expect(session.state.chats.map((chat) => chat.id)).toEqual([A])
  })

  it('reads the list again when the browser is online again', async () => {
    const { session, listReads } = await mountWithFailedList()

    window.dispatchEvent(new Event('online'))
    await settle()

    expect(listReads()).toBe(2)
    expect(session.state.chatsStatus).toBe('ready')
  })

  it('reads the list again when the tab is shown again, not while it is hidden', async () => {
    const page = pageVisibility()
    const { session, listReads } = await mountWithFailedList()

    page.hide()
    await settle()
    expect(listReads()).toBe(1)

    page.show()
    await settle()
    expect(listReads()).toBe(2)
    expect(session.state.chatsStatus).toBe('ready')
  })

  it('leaves a loaded list alone on the same signals', async () => {
    const { listReads, reconnect } = await mountWithFailedList()
    window.dispatchEvent(new Event('online'))
    await settle()
    expect(listReads()).toBe(2)

    window.dispatchEvent(new Event('online'))
    await reconnect()
    document.dispatchEvent(new Event('visibilitychange'))
    await settle()
    expect(listReads()).toBe(2)
  })

  it('stops listening once the panel is gone', async () => {
    const { wrapper, hub, listReads } = await mountWithFailedList()
    wrapper.unmount()
    expect(hub.liveCount()).toBe(0)

    window.dispatchEvent(new Event('online'))
    await settle()
    expect(listReads()).toBe(1)
  })
})
