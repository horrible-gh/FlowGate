import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { RUN_POLL_MS, createConversationSession } from '@/features/conversation/conversationSession'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import type { StatusActivity } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'

function setup(init: Partial<ConversationFakeData> = {}, timers = false) {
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
  })
  // Without timers every session wait ends at once; with timers the test moves fake time forward.
  const session = createConversationSession({ source: fake.source, sleep: timers ? undefined : async () => undefined })
  return { session, ...fake }
}

const argsOf = (calls: ConversationCall[], name: string) => calls.filter((c) => c.method === name).map((c) => c.args)
const runLine = (session: ReturnType<typeof setup>['session']) =>
  session.timeline.value.find((item) => item.kind === 'status' && item.activity.code === 'run_running')

describe('the run in progress line', () => {
  it('shows the AI and the access from the press on, takes the applied access from the server and goes at the end', async () => {
    const clock = fakeClock()
    const { session, data, calls } = setup({ settings: { ...DEFAULT_CHAT_SETTINGS, sourceAccessMode: 'edit_once' } }, true)
    data.runs['run-1'] = ['running', 'running', 'finished']
    data.runDetails['run-1'] = { runId: 'run-1', status: 'running', endReason: null, docRef: A, actionScope: 'chat', providerId: 'sonnet',
      providerName: null, sourceAccess: 'read', startedAt: '2026-10-06T08:04:00Z' }
    await session.setScope(SCOPE)
    await settle()
    session.selectProvider('sonnet')

    const invoking = session.invokeAi()
    // From the press on: the pinned AI and the access the stored mode gives (an edit once is an edit).
    expect(session.state.runId).toBe('starting')
    expect(runLine(session)).toMatchObject({ activity: { tone: 'info', createdAt: null, run: { providerName: 'Sonnet 5', access: 'read_write' } } })
    await invoking
    expect(session.state.runId).toBe('run-1')
    expect(session.timeline.value.at(-1)?.key).toBe('status:local-status-run-running')

    // The detail says what the server applied: an edit once that lost its claim runs as read, and that is what shows.
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(argsOf(calls, 'fetchRun')).toContainEqual(['run-1'])
    expect(runLine(session)).toMatchObject({ activity: { run: { providerName: 'Sonnet 5', access: 'read' } } })

    data.runDetails['run-1'] = { ...data.runDetails['run-1'], status: 'finished', endReason: 'exited', outcome: 'complete', exitCode: 0,
      finishedAt: '2026-10-06T08:05:00Z' }
    data.turns[A].push(conversationTurn(3, 'ai', 'done', '2026-10-06T08:05:00Z', { sourceRunId: 'run-1' }))
    await clock.advance(RUN_POLL_MS)
    await settle()
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(session.state.runId).toBeNull()
    expect(runLine(session)).toBeUndefined()
    expect(session.state.runDisplay).toBeNull()
  })

  it('an adopted run shows the line at once and its AI and access from the first detail read', async () => {
    const clock = fakeClock()
    const { session, data } = setup({ activeRun: 'run-9' }, true)
    data.runs['run-9'] = ['running']
    data.runDetails['run-9'] = { runId: 'run-9', status: 'running', endReason: null, docRef: A, actionScope: 'chat',
      providerName: 'Claude Opus 5.5 (AG)', sourceAccess: 'read_write' }
    await session.setScope(SCOPE)
    await settle()
    expect(session.state.runId).toBe('run-9')
    expect(runLine(session)).toMatchObject({ activity: { run: { providerName: null, access: null } } })
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(runLine(session)).toMatchObject({ activity: { run: { providerName: 'Claude Opus 5.5 (AG)', access: 'read_write' } } })
  })

  it('a call refused before any run leaves no run line', async () => {
    const { session, once } = setup()
    await session.setScope(SCOPE)
    await settle()
    once('startChatRun', async () => { throw conversationRequestError(422, 'bad request') })
    await session.invokeAi()
    expect(session.state.runId).toBeNull()
    expect(runLine(session)).toBeUndefined()
  })

  it('the line reads AI · name · access, each once it is known', async () => {
    const line = (run: StatusActivity['run']): StatusActivity => ({ kind: 'status', id: 'x', createdAt: null, tone: 'info', code: 'run_running', text: null, run })
    const { wrapper } = await mountApp(TimelineActivity, { props: { activity: line({ providerName: 'Claude Opus 5.5 (AG)', access: 'read_write' }) } })
    expect(wrapper.get('[data-test="tl-status"]').text()).toBe('AI가 답하는 중… · Claude Opus 5.5 (AG) · 편집')
    expect(wrapper.findAll('[data-test="tl-running-dots"] i')).toHaveLength(3)
    expect(wrapper.get('[data-test="tl-status"]').classes()).toContain('tl-status--running')
    await wrapper.setProps({ activity: line({ providerName: 'Claude Opus 5.5 (AG)', access: 'execute' }) })
    expect(wrapper.get('[data-test="tl-status"]').text()).toBe('AI가 답하는 중… · Claude Opus 5.5 (AG) · 실행')
    await wrapper.setProps({ activity: line({ providerName: null, access: 'read' }) })
    expect(wrapper.get('[data-test="tl-status"]').text()).toBe('AI가 답하는 중… · 읽기')
    // Not an error: nothing to copy.
    expect(wrapper.find('[data-test="tl-status-copy"]').exists()).toBe(false)
  })
})
