import { describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import type { CommandRequestActivity, ConversationActivity } from '@/features/conversation/types'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_SCOPE, basicsSleep, pendingCommand, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const commandOf = (list: readonly ConversationActivity[], id: string) =>
  list.find((a): a is CommandRequestActivity => a.kind === 'command' && a.id === id)

describe('deciding a command request', () => {
  it('approves and rejects through the source and takes no second decision', async () => {
    const { session, callsOf, countOf } = sessionRig({
      activities: {
        [BASICS_CHAT_A]: [
          { kind: 'command', id: 'k1', createdAt: null, command: 'git diff', state: 'pending_approval' },
          { kind: 'command', id: 'k2', createdAt: null, command: 'rm -rf', state: 'pending_approval' },
        ],
      },
    })
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.decideCommand('k1', 'approve')
    await session.decideCommand('k2', 'reject')
    expect(callsOf('decideCommand')).toContainEqual([BASICS_CHAT_A, 'k1', 'approve'])
    expect(callsOf('decideCommand')).toContainEqual([BASICS_CHAT_A, 'k2', 'reject'])
    const states = session.state.activities.map((a) => (a.kind === 'command' ? a.state : null))
    expect(states).toEqual(['approved', 'rejected'])
    // A decided request takes no second decision.
    await session.decideCommand('k1', 'reject')
    expect(countOf('decideCommand')).toBe(2)
  })

  it('puts a request back to pending when the decision fails and records the failure as a chat line', async () => {
    const { session, failNext } = sessionRig({
      activities: { [BASICS_CHAT_A]: [{ kind: 'command', id: 'k1', createdAt: null, command: 'x', state: 'pending_approval' }] },
    })
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('decideCommand', conversationRequestError(500, 'boom'))
    await session.decideCommand('k1', 'approve')
    expect(session.state.activities[0]).toMatchObject({ state: 'pending_approval' })
    // The failure is a line of the chat history, not a notice.
    expect(session.state.notice).toBeNull()
    expect(session.state.activities.find((a) => a.kind === 'status')).toMatchObject({ code: 'command_decision_failed', text: 'boom', chatError: true })
  })
})

describe('command decision recovery', () => {
  async function opened(init: Parameters<typeof sessionRig>[0] = {}) {
    const rig = sessionRig({ activities: { [BASICS_CHAT_A]: [pendingCommand('k1')] }, ...init })
    await rig.session.setScope(BASICS_SCOPE)
    await settle()
    return rig
  }

  it('turns the card into the answered request and reads the activity once more after a success', async () => {
    const { session, countOf } = await opened()
    const reads = countOf('listActivities')
    await session.decideCommand('k1', 'reject')
    expect(commandOf(session.state.activities, 'k1')).toMatchObject({ state: 'rejected', rejectedBy: 'user' })
    expect(countOf('listActivities')).toBe(reads + 1)
  })

  it('shows approving only while the call is in flight and sends nothing on a second press', async () => {
    const { session, data, countOf, once } = await opened()
    const answer = deferred<CommandRequestActivity>()
    once('decideCommand', () => answer.promise)
    const done = session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approving')
    expect(session.state.deciding).toEqual(['k1'])
    // A second press while in flight sends nothing.
    await session.decideCommand('k1', 'approve')
    expect(countOf('decideCommand')).toBe(1)
    data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'approved' }]
    answer.resolve({ ...pendingCommand('k1'), state: 'approved' })
    await done
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approved')
    expect(session.state.deciding).toEqual([])
  })

  it('puts the card back, shows the server state and says it was already handled after a 409 without retrying', async () => {
    const { session, data, countOf, once } = await opened()
    once('decideCommand', async () => {
      data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'cancelled', errorCode: 'chat_command_run_finished' }]
      throw conversationRequestError(409, 'run finished', 'chat_command_run_finished')
    })
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')).toMatchObject({ state: 'cancelled', errorCode: 'chat_command_run_finished' })
    expect(session.state.notice).toMatchObject({ code: 'command_already_handled' })
    expect(countOf('decideCommand')).toBe(1)
  })

  it('keeps the server state, hides the decision and keeps it hidden across reads after a 403', async () => {
    const { session, countOf, failNext } = await opened()
    failNext('decideCommand', conversationRequestError(403, 'not yours', 'chat_command_decision_forbidden'))
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')).toMatchObject({ state: 'pending_approval', decisionForbidden: true })
    expect(session.state.notice).toMatchObject({ code: 'command_decision_forbidden' })
    await session.decideCommand('k1', 'approve')
    expect(countOf('decideCommand')).toBe(1)
  })

  it('reads again and lets the card go after a 404 when the server no longer has it', async () => {
    const { session, data, once } = await opened()
    once('decideCommand', async () => {
      data.activities[BASICS_CHAT_A] = []
      throw conversationRequestError(404, 'gone', 'chat_command_not_found')
    })
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')).toBeUndefined()
    expect(session.state.notice).toBeNull()
  })

  it('puts the card back to pending after a gateway error or a lost answer so it can be pressed again', async () => {
    const { session, countOf, failNext } = await opened()
    failNext('decideCommand', conversationRequestError(502, 'bad gateway'))
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('pending_approval')
    // The server answered, so the server keeps the line of the chat history.
    expect(session.state.notice).toBeNull()
    const errorLines = () => session.state.activities.filter((a) => a.kind === 'status' && a.chatError)
    expect(errorLines()).toMatchObject([{ code: 'command_decision_failed', text: 'bad gateway' }])
    expect(countOf('recordChatError')).toBe(1)
    failNext('decideCommand', new ConversationRequestError('offline', null, null))
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('pending_approval')
    // No answer: the record would not get through either, so this browser keeps it.
    expect(countOf('recordChatError')).toBe(1)
    expect(errorLines().map((a) => a.kind === 'status' && a.code)).toEqual(['command_decision_failed', 'command_decision_failed'])
    expect(Object.keys(localStorage).some((key) => key.endsWith(`.chat.errors.${BASICS_CHAT_A}`))).toBe(true)
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approved')
    expect(countOf('decideCommand')).toBe(3)
  })

  it('drops a read that started before the decision answered because it may still say pending', async () => {
    const clock = basicsSleep()
    const { session, once, answerNext } = sessionRig(
      { activities: { [BASICS_CHAT_A]: [pendingCommand('k1')] }, runs: { 'run-1': ['running', 'running'] } },
      { sleep: clock.sleep },
    )
    answerNext('startChatRun', 'run-1')
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.invokeAi()
    // A polling tick's read is in flight and will answer with the old, pending state.
    const stale = deferred<ConversationActivity[]>()
    let staleRequested = false
    once('listActivities', () => {
      staleRequested = true
      return stale.promise
    })
    await clock.tick()
    expect(staleRequested).toBe(true)
    // The decision answers meanwhile; its own read is still on the way when the stale one lands.
    const fresh = deferred<ConversationActivity[]>()
    once('listActivities', () => fresh.promise)
    const deciding = session.decideCommand('k1', 'approve')
    await settle()
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approved')
    stale.resolve([pendingCommand('k1')])
    await settle()
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approved')
    fresh.resolve([{ ...pendingCommand('k1'), state: 'running' }])
    await deciding
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('running')
  })

  it('does not decide a request that is not pending', async () => {
    const { session, countOf } = await opened({ activities: { [BASICS_CHAT_A]: [{ ...pendingCommand('k1'), state: 'running' }] } })
    await session.decideCommand('k1', 'approve')
    expect(countOf('decideCommand')).toBe(0)
  })
})
