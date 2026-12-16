import { describe, expect, it } from 'vitest'
import { CHAT_EVENT_COALESCE_MS, CHAT_REFRESH_EVENTS } from '@/features/conversation/conversationEvents'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { panelEventHub } from '@testkit/seed/features/conversation/panelEventHub'
import { callsOf, mountPanel, PANEL_FLOW, panelSession, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
const OTHER_FLOW = 'p.m.0002'

const chats = [{ id: A, title: 'A', updatedAt: null }, { id: B, title: 'B', updatedAt: null }]
const turns = { [A]: [conversationTurn(1, 'user', 'fix it')], [B]: [conversationTurn(1, 'user', 'other')] }

// The AI call of every chat stays running, so an adopted run keeps polling.
const stillRunning = async (runId: string) => ({
  runId, status: 'running' as const, endReason: null, outcome: null, exitCode: null, docRef: A, actionScope: 'chat', groupId: PANEL_FLOW,
})

async function mountWithStream(props: Record<string, unknown> = {}) {
  const hub = panelEventHub()
  const panel = await mountPanel({ chats, turns: { [A]: [...turns[A]], [B]: [...turns[B]] } }, { subscribeEvents: hub.subscribe, ...props }, { fetchRun: stillRunning })
  return { ...panel, hub, reads: (method: string) => callsOf(panel.calls, method).length }
}

const bodiesOf = (panel: Pick<MountedPanel, 'findAll'>) =>
  panel.findAll('tl-message').map((message) => message.find('.tl-text').text())

// Frames of one burst are read together once the coalescing window of the first has passed.
async function afterWindow(clock: ReturnType<typeof fakeClock>): Promise<void> {
  await clock.advance(CHAT_EVENT_COALESCE_MS)
  await settle()
}

describe('the panel follows the server events of the open chat', () => {
  it('subscribes once for the project and shows a message stored elsewhere when its coalescing window ends', async () => {
    const clock = fakeClock()
    const panel = await mountWithStream()
    const { hub, data } = panel
    expect(hub.subscribed).toHaveLength(1)
    expect(hub.subscribed[0].projectId).toBe('p')
    expect([...hub.subscribed[0].events].sort()).toEqual([...CHAT_REFRESH_EVENTS].sort())

    data.turns[A].push(conversationTurn(2, 'user', 'from another window'))
    hub.emit({ type: 'conversation_turn_appended', groupId: PANEL_FLOW, docId: A })
    await clock.advance(CHAT_EVENT_COALESCE_MS - 1)
    await settle()
    expect(bodiesOf(panel)).toEqual(['fix it'])
    await clock.advance(1)
    await settle()
    expect(bodiesOf(panel)).toEqual(['fix it', 'from another window'])

    // Another chat's or Flow's frame reads nothing.
    const reads = panel.reads('fetchTurns')
    hub.emit({ type: 'conversation_turn_appended', groupId: PANEL_FLOW, docId: B })
    hub.emit({ type: 'conversation_turn_appended', groupId: OTHER_FLOW, docId: A })
    await afterWindow(clock)
    expect(panel.reads('fetchTurns')).toBe(reads)
  })

  it('reads once for frames that arrive within one coalescing window', async () => {
    const clock = fakeClock()
    const { hub, reads } = await mountWithStream()
    const turnReads = reads('fetchTurns')
    const activityReads = reads('listActivities')
    hub.emit({ type: 'conversation_turn_appended', groupId: PANEL_FLOW, docId: A })
    hub.emit({ type: 'chat_command_updated', groupId: PANEL_FLOW, payload: { doc_id: A } })
    hub.emit({ type: 'chat_run_changes', groupId: PANEL_FLOW, payload: { doc_id: A } })
    await afterWindow(clock)
    expect(reads('fetchTurns')).toBe(turnReads + 1)
    expect(reads('listActivities')).toBe(activityReads + 1)
  })

  it('adopts and polls a run that another window started', async () => {
    const clock = fakeClock()
    const { hub, data, wrapper, find } = await mountWithStream()
    expect(find('conv-chat-running').exists()).toBe(false)
    expect(panelSession(wrapper).running.value).toBe(false)
    data.activeRun = 'r9'
    hub.emit({ type: 'ai_invoke_started', groupId: PANEL_FLOW, docId: A, payload: { run_id: 'r9', doc_ref: A } })
    await afterWindow(clock)
    expect(panelSession(wrapper).state.runId).toBe('r9')
    expect(find('conv-chat-running').exists()).toBe(true)
  })

  it('reads the run, the activities and the run history again when the stream reconnects', async () => {
    const clock = fakeClock()
    const { hub, reads } = await mountWithStream()
    const active = reads('fetchActiveChatRun')
    const activities = reads('listActivities')
    const history = reads('listRuns')
    hub.resync()
    await afterWindow(clock)
    expect(reads('fetchActiveChatRun')).toBe(active + 1)
    expect(reads('listActivities')).toBe(activities + 1)
    expect(reads('listRuns')).toBe(history + 1)
  })

  it('drops a pending signal when another chat is opened before its window ends', async () => {
    const clock = fakeClock()
    const { hub, find, findAll, calls } = await mountWithStream()
    const readsOfA = () => callsOf(calls, 'listActivities').filter((args) => args[0] === A).length
    hub.emit({ type: 'chat_command_updated', groupId: PANEL_FLOW, payload: { doc_id: A } })
    await find('conv-list-btn').trigger('click')
    await findAll('conv-list-item')[1].trigger('click')
    await settle()
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('B')
    const before = readsOfA()
    await afterWindow(clock)
    expect(readsOfA()).toBe(before)
  })

  it('unsubscribes from the stream when the panel goes away', async () => {
    const { hub, wrapper } = await mountWithStream()
    expect(hub.liveCount()).toBe(1)
    wrapper.unmount()
    expect(hub.liveCount()).toBe(0)
  })

  it('still shows the chat without a stream and hears nothing', async () => {
    const panel = await mountWithStream({ subscribeEvents: undefined })
    expect(panel.find('conv-log-loading').exists()).toBe(false)
    expect(panel.find('conv-log-error').exists()).toBe(false)
    expect(bodiesOf(panel)).toEqual(['fix it'])
  })
})
