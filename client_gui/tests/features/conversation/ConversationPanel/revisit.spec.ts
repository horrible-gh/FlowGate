import { describe, expect, it } from 'vitest'
import { REVISIT_CATCHUP_MIN_MS, RUN_POLL_MS } from '@/features/conversation/conversationSession'
import type { WorkChangeActivity } from '@/features/conversation/types'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, PANEL_FLOW, panelSession, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const chats = [{ id: A, title: 'A', updatedAt: null }]

const runIn = (status: 'running' | 'finished') => async (runId: string) => ({
  runId,
  status,
  endReason: status === 'finished' ? 'exited' : null,
  outcome: status === 'finished' ? 'complete' : null,
  exitCode: status === 'finished' ? 0 : null,
  docRef: A,
  actionScope: 'chat',
  groupId: PANEL_FLOW,
})

function lateChange(): WorkChangeActivity {
  return {
    kind: 'change', id: 'r0', runId: 'r0', createdAt: null, anchor: { seq: 2, position: 'after', state: 'reply' },
    files: [{ path: 'src/late.ts', status: 'M', insertions: 3, deletions: 1 }], filesChanged: 1, insertions: 3, deletions: 1,
  }
}

const readsOf = (panel: MountedPanel, method: string) => callsOf(panel.calls, method).length
const focusWindow = async () => {
  window.dispatchEvent(new Event('focus'))
  await settle()
}
const startAiCall = async (panel: MountedPanel) => {
  await panel.find('conv-more-btn').trigger('click')
  await panel.find('conv-invoke-ai').trigger('click')
  await settle()
}

describe('coming back to a panel that is shown', () => {
  it('catches the open chat up once on a return, shows a late run change and does nothing while hidden', async () => {
    const page = pageVisibility()
    const clock = fakeClock()
    const panel = await mountPanel({
      chats,
      turns: { [A]: [conversationTurn(1, 'user', 'fix it', '2026-10-06T08:00:00Z'), conversationTurn(2, 'ai', 'fixed', '2026-10-06T08:01:00Z', { sourceRunId: 'r0' })] },
    }, {}, { fetchRun: runIn('finished') })
    expect(panelSession(panel.wrapper).state.turnsStatus).toBe('ready')
    expect(panel.findAll('tl-change')).toHaveLength(0)
    panel.data.activities[A] = [lateChange()]
    const reads = readsOf(panel, 'listActivities')

    page.hide()
    await settle()
    await focusWindow()
    expect(readsOf(panel, 'listActivities')).toBe(reads)

    page.show()
    await settle()
    expect(readsOf(panel, 'listActivities')).toBe(reads + 1)
    expect(panel.findAll('tl-change')).toHaveLength(1)
    const shown = Array.from(panel.wrapper.element.querySelectorAll('[data-test="tl-message"], [data-test="tl-change"]'))
    expect(shown.map((node) => node.getAttribute('data-test'))).toEqual(['tl-message', 'tl-message', 'tl-change'])
    expect(panel.findAll('tl-message').map((message) => message.attributes('data-seq'))).toEqual(['1', '2'])

    // The focus of the same return falls inside the gap: no second read.
    clock.setNow(clock.now() + 500)
    await focusWindow()
    expect(readsOf(panel, 'listActivities')).toBe(reads + 1)
    clock.setNow(clock.now() + REVISIT_CATCHUP_MIN_MS)
    await focusWindow()
    expect(readsOf(panel, 'listActivities')).toBe(reads + 2)
    expect(panel.findAll('tl-change')).toHaveLength(1)
  })

  it('wakes the poll of a running AI call on a return instead of reading beside it', async () => {
    const page = pageVisibility()
    fakeClock()
    let status: 'running' | 'finished' = 'finished'
    const panel = await mountPanel({
      chats,
      turns: { [A]: [conversationTurn(1, 'user', 'fix it', '2026-10-06T08:00:00Z'), conversationTurn(2, 'ai', 'fixed', '2026-10-06T08:01:00Z', { sourceRunId: 'r0' })] },
    }, {}, { fetchRun: (runId: string) => runIn(status)(runId) })
    status = 'running'
    panel.once('startChatRun', async () => 'r1')
    await startAiCall(panel)
    expect(panelSession(panel.wrapper).running.value).toBe(true)
    const ticks = readsOf(panel, 'fetchRun')
    const history = readsOf(panel, 'listRuns')

    page.show()
    await settle()
    await focusWindow()
    // One tick now; the focus of the same return adds none, and the history is not read.
    expect(readsOf(panel, 'fetchRun')).toBe(ticks + 1)
    expect(readsOf(panel, 'listRuns')).toBe(history)
    expect(panelSession(panel.wrapper).state.runId).toBe('r1')
  })

  it('reads the activities again when the open chat is reloaded after a failed first read', async () => {
    fakeClock()
    const panel = await mountPanel({ chats, turns: { [A]: [conversationTurn(1, 'user', 'fix it', '2026-10-06T08:00:00Z'), conversationTurn(2, 'ai', 'fixed', '2026-10-06T08:01:00Z')] } }, {}, {},
      (fake) => fake.once('fetchTurns', async () => { throw new Error('server down') }))
    expect(panel.find('conv-log-error').exists()).toBe(true)
    expect(panel.findAll('tl-change')).toHaveLength(0)
    panel.data.activities[A] = [lateChange()]
    const reads = readsOf(panel, 'listActivities')

    await panel.find('conv-log-error').find('.conv-log-retry').trigger('click')
    await settle()
    expect(readsOf(panel, 'listActivities')).toBe(reads + 1)
    expect(panel.findAll('tl-change')).toHaveLength(1)
  })
})

describe('showing the Dock chat tab again', () => {
  it('recovers the chat on each return after the minimum gap, and not on a window focus while another tab is shown', async () => {
    const clock = fakeClock()
    const panel = await mountPanel({ chats, turns: { [A]: [conversationTurn(1, 'user', 'fix it')] } }, { active: false }, { fetchRun: runIn('running') })
    const reads = () => readsOf(panel, 'listActivities')
    const before = reads()
    await focusWindow()
    expect(reads()).toBe(before)

    await panel.wrapper.setProps({ active: true })
    await settle()
    expect(reads()).toBe(before + 1)

    // Within the minimum gap a second return reads nothing more.
    await panel.wrapper.setProps({ active: false })
    await panel.wrapper.setProps({ active: true })
    await settle()
    expect(reads()).toBe(before + 1)
    clock.setNow(clock.now() + REVISIT_CATCHUP_MIN_MS)
    await panel.wrapper.setProps({ active: false })
    await panel.wrapper.setProps({ active: true })
    await settle()
    expect(reads()).toBe(before + 2)
  })

  it('wakes the poll of a running AI call on a return instead of waiting for the next poll', async () => {
    const clock = fakeClock()
    const panel = await mountPanel({ chats, turns: { [A]: [conversationTurn(1, 'user', 'fix it')] } }, {}, { fetchRun: runIn('running') })
    panel.once('startChatRun', async () => 'r1')
    await startAiCall(panel)
    expect(panelSession(panel.wrapper).state.runId).toBe('r1')
    const ticks = readsOf(panel, 'fetchRun')

    await focusWindow()
    expect(readsOf(panel, 'fetchRun')).toBe(ticks + 1)
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(readsOf(panel, 'fetchRun')).toBe(ticks + 2)
  })
})
