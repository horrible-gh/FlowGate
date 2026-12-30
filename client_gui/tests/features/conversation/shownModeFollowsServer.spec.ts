import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { SOURCE_MODE_EVENT } from '@/features/conversation/conversationEvents'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatSettings, ConversationScope, SourceAccessMode } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { panelChats } from '@testkit/seed/features/conversation/panelChatData'
import { panelEventHub } from '@testkit/seed/features/conversation/panelEventHub'
import { callsOf, mountPanel, PANEL_FLOW } from '@testkit/seed/features/conversation/panelMount'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The mode buttons show what the server gives an AI call: a mode changed anywhere else (another window, an edit-once
// taken by a call) is shown as soon as the server says so, and never undoes what the user is saving here.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
beforeEach(() => localStorage.clear())

async function openSession(mode: SourceAccessMode) {
  const fake = createConversationSourceFake({
    chats: [{ id: A, title: 'A', updatedAt: null }],
    turns: { [A]: [conversationTurn(1, 'user', 'look')] },
    settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: mode },
  })
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await flushPromises()
  const answer = (value: SourceAccessMode, scope?: ConversationScope): ChatSettings =>
    ({ ...fake.data.settings, sourceAccessMode: value, sourceAccessScope: scope ?? null })
  return { ...fake, session, answer, shown: () => session.state.settings.sourceAccessMode }
}

describe('the mode shown follows the server', () => {
  it('shows a mode changed elsewhere, and the next call carries it', async () => {
    const { data, session, shown, calls } = await openSession('edit')
    data.settings.sourceAccessMode = 'read_only'
    await session.refreshSourceMode()
    expect(shown()).toBe('read_only')
    await session.invokeAi()
    expect(calls.filter((call) => call.method === 'startChatRun').at(-1)?.args[4]).toBe('read_only')
  })

  it('locks no button while it reads', async () => {
    const { once, session, answer, shown } = await openSession('edit')
    const gate = deferred()
    once('fetchChatSettings', async (scope?: ConversationScope) => { await gate.promise; return answer('read_only', scope) })
    const reading = session.refreshSourceMode()
    await flushPromises()
    expect(session.state.pendingSourceMode).toBeNull()
    gate.resolve()
    await reading
    expect(shown()).toBe('read_only')
  })

  it('takes the newest of overlapping reads, whichever answers last', async () => {
    const { once, session, answer, shown } = await openSession('edit')
    const gate = deferred()
    once('fetchChatSettings', async (scope?: ConversationScope) => { await gate.promise; return answer('edit_once', scope) })
    const older = session.refreshSourceMode()
    await flushPromises()
    once('fetchChatSettings', async (scope?: ConversationScope) => answer('read_only', scope))
    await session.refreshSourceMode()
    gate.resolve()
    await older
    expect(shown()).toBe('read_only')
  })

  it('never undoes a mode the user pressed while it was reading', async () => {
    const { once, session, answer, shown } = await openSession('edit')
    const gate = deferred()
    once('fetchChatSettings', async (scope?: ConversationScope) => { await gate.promise; return answer('edit', scope) })
    const reading = session.refreshSourceMode()
    await flushPromises()
    await session.setSourceMode('read_only')
    gate.resolve()
    await reading
    expect(shown()).toBe('read_only')
  })

  it('reads the mode again before the next call when its read failed', async () => {
    const { data, once, session, shown, calls } = await openSession('edit')
    data.settings.sourceAccessMode = 'read_only'
    once('fetchChatSettings', async () => { throw conversationRequestError(503, 'down') })
    await session.refreshSourceMode()
    await session.invokeAi()
    expect(calls.filter((call) => call.method === 'startChatRun').at(-1)?.args[4]).toBe('read_only')
    expect(shown()).toBe('read_only')
  })
})

describe('the open panel hears that the mode changed', () => {
  async function mountShowing(mode: SourceAccessMode) {
    const hub = panelEventHub()
    const seed = panelChats()
    const panel = await mountPanel({ ...seed, settings: { ...DEFAULT_CHAT_SETTINGS, sourceAccessMode: mode } }, { subscribeEvents: hub.subscribe })
    const pressed = () => panel.find('conv-source-mode').findAll('button').map((button) => button.attributes('aria-pressed') === 'true')
    return { ...panel, hub, pressed }
  }

  it('moves the button on the event of its own Flow only', async () => {
    const { data, hub, pressed, calls } = await mountShowing('edit')
    expect(pressed()).toEqual([false, false, false, true])
    data.settings.sourceAccessMode = 'read_only'
    const reads = callsOf(calls, 'fetchChatSettings').length
    hub.emit({ type: SOURCE_MODE_EVENT, groupId: 'p.m.0009' })
    await settle()
    expect(callsOf(calls, 'fetchChatSettings')).toHaveLength(reads)
    hub.emit({ type: SOURCE_MODE_EVENT, groupId: PANEL_FLOW })
    await settle()
    expect(pressed()).toEqual([true, false, false, false])
  })

  it('shows edit-once while its answer is written and read once the server says it is over', async () => {
    const { data, hub, pressed } = await mountShowing('edit_once')
    expect(pressed()).toEqual([false, false, true, false])
    data.settings.sourceAccessMode = 'read_only'
    hub.emit({ type: SOURCE_MODE_EVENT, groupId: PANEL_FLOW })
    await settle()
    expect(pressed()).toEqual([true, false, false, false])
  })

  it('shows the eye while cards run and edit again once they stop, without a reload', async () => {
    const { data, hub, pressed } = await mountShowing('edit')
    for (const [mode, on] of [['read_only', 0], ['edit', 3]] as const) {
      data.settings.sourceAccessMode = mode
      hub.emit({ type: SOURCE_MODE_EVENT, groupId: PANEL_FLOW })
      await settle()
      expect(pressed().indexOf(true)).toBe(on)
    }
  })

  it('shows … on a wider mode pressed during an answer, locks nothing, and turns it on when the answer ends', async () => {
    const { data, find, hub, pressed, once, calls } = await mountShowing('read_only')
    const buttons = () => find('conv-source-mode').findAll('button')
    const waits = () => buttons().map((button) => button.text() === '…')
    once('saveChatSettings', async (_patch: unknown, scope?: ConversationScope) => {
      data.settings.sourceAccessNextMode = 'edit'
      return { ...data.settings, sourceAccessScope: scope ?? null }
    })
    await buttons()[3]!.trigger('click')
    await settle()
    expect(callsOf(calls, 'saveChatSettings').at(-1)?.[0]).toEqual({ source_access_mode: 'edit' })
    expect(pressed()).toEqual([true, false, false, false])
    expect(waits()).toEqual([false, false, false, true])
    expect(buttons().every((button) => button.attributes('disabled') === undefined)).toBe(true)

    data.settings.sourceAccessMode = 'edit'
    data.settings.sourceAccessNextMode = undefined
    hub.emit({ type: SOURCE_MODE_EVENT, groupId: PANEL_FLOW })
    await settle()
    expect(pressed()).toEqual([false, false, false, true])
    expect(waits()).toEqual([false, false, false, false])
  })

  it('reads the mode again when the stream reconnects', async () => {
    const { data, hub, pressed } = await mountShowing('edit')
    data.settings.sourceAccessMode = 'read_only'
    hub.resync()
    await settle()
    expect(pressed()).toEqual([true, false, false, false])
  })
})
