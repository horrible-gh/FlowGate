import { describe, expect, it } from 'vitest'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_SCOPE, neverSleep, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { settle } from '@testkit/time/settle'

describe('AI run', () => {
  it('runs and picks up the reply without start and finish lines in the timeline', async () => {
    const { session, data, callsOf, countOf } = sessionRig()
    data.replies['run-1'] = { chatId: BASICS_CHAT_A, turn: turn(3, 'ai', 'reply', '2026-10-06T08:10:00Z') }
    await session.setScope(BASICS_SCOPE)
    await settle()
    session.selectProvider('sonnet')
    await session.invokeAi()
    expect(callsOf('startChatRun')).toContainEqual([BASICS_CHAT_A, 'sonnet', expect.any(String), expect.any(String), 'read_only'])
    await settle()
    expect(session.running.value).toBe(false)
    expect(session.state.turns.at(-1)?.body).toBe('reply')
    const statuses = session.state.activities.filter((a) => a.kind === 'status').map((a) => (a.kind === 'status' ? a.code : null))
    // The reply itself is the news: no run started and run finished lines.
    expect(statuses).toEqual([])
    // A delivered answer reads the settings again: an edit once mode may have been used up.
    expect(countOf('fetchChatSettings')).toBeGreaterThanOrEqual(2)
  })

  it('adopts the run that already owns the group after a 409 run in progress', async () => {
    const { session, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('startChatRun', Object.assign(conversationRequestError(409, 'busy', 'run_in_progress'), { runId: 'run-x' }))
    await session.invokeAi()
    await settle()
    expect(callsOf('fetchRun')).toContainEqual(['run-x'])
  })

  it('re-attaches to a chat run still running when the chat opens and cancels it on stop', async () => {
    const { session, callsOf } = sessionRig({ activeRun: 'run-live', runs: { 'run-live': ['running'] } }, { sleep: neverSleep })
    await session.setScope(BASICS_SCOPE)
    await settle()
    expect(callsOf('fetchActiveChatRun')).toContainEqual([BASICS_CHAT_A])
    expect(session.state.runId).toBe('run-live')
    await session.stopRun()
    expect(callsOf('cancelRun')).toContainEqual(['run-live'])
    // the stop the server took lets the screen go at once; the run's end is still read behind it.
    expect(session.state.cancelling).toBe(false)
    expect(session.state.runId).toBeNull()
  })

  it('stores a message sent while a run is in flight and warns when no AI is offered', async () => {
    // An AI that is answering no longer holds the send.
    const { session, countOf } = sessionRig({ activeRun: 'run-live', runs: { 'run-live': ['running'] } }, { sleep: neverSleep })
    await session.setScope(BASICS_SCOPE)
    await settle()
    expect(await session.send('x')).toBe(true)
    expect(countOf('postTurn')).toBe(1)
    expect(countOf('startChatRun')).toBe(0)

    const none = sessionRig({}, { overrides: { listProviders: async () => ({ providers: [], defaultProviderId: null }) } })
    await none.session.setScope(BASICS_SCOPE)
    await settle()
    await none.session.invokeAi()
    expect(none.countOf('startChatRun')).toBe(0)
    expect(none.session.state.notice).toMatchObject({ code: 'no_provider' })
  })
})

describe('settings and mention', () => {
  it('moves the source mode only after the server confirms it', async () => {
    const { session, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('saveChatSettings', conversationRequestError(500, 'nope'))
    await session.setSourceMode('edit')
    expect(session.state.settings.sourceAccessMode).toBe('read_only')
    await session.setSourceMode('edit')
    expect(callsOf('saveChatSettings').at(-1)).toEqual([{ source_access_mode: 'edit' }, BASICS_SCOPE, BASICS_CHAT_A])
    expect(session.state.settings.sourceAccessMode).toBe('edit')
  })

  it('issues the chat mention of the active chat', async () => {
    const { session, callsOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    expect(await session.issueMention()).toBe(`@mention ${BASICS_CHAT_A}`)
    expect(callsOf('issueChatMention')).toContainEqual([BASICS_CHAT_A])
  })
})
