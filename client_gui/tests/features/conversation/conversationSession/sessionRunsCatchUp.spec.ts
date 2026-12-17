import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { FINAL_ACTIVITY_READ_ATTEMPTS } from '@/features/conversation/conversationSession'
import type { ConversationActivity, ConversationTurn, TurnsPage } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openChat, pollRuns, serveRuns } from '@testkit/seed/features/conversation/sessionRunsHarness'
import {
  RUNS_CHAT_A, RUNS_CHAT_B, FAILED_RUN, RUNNING_RUN, after, changeCards, chatRows, commandCard, commandStateOf, placedKeys, statusCodes, turnsPage, workChange,
} from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { deferred } from '@testkit/time/deferred'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock
beforeEach(() => { clock = fakeClock() })
const poll = (n = 1) => pollRuns(clock, n)
const readsOfChat = (calls: unknown[][], chatId: string) => calls.filter((call) => call[0] === chatId).length

describe('a catch-up reads turns, then activities, then the run history', () => {
  it('shows no card and no error after a failed first activity read, and selecting the same chat again repairs it', async () => {
    const chat = await openChat({
      chats: chatRows(RUNS_CHAT_A),
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'fix it'), turn(2, 'ai', 'fixed', null, { sourceRunId: 'r0' })] },
      activities: { [RUNS_CHAT_A]: [workChange('r0', after(2))] },
    }, (script) => script.once('listActivities', async () => { throw conversationRequestError(500, 'isolated activity read down') }))
    const { session, countOf, callIndex } = chat
    expect(countOf('listActivities')).toBe(1)
    expect(changeCards(session)).toEqual([])
    expect(session.state.notice).toBeNull()

    const turnCall = countOf('fetchTurns')
    const activityCall = countOf('listActivities')
    const historyCall = countOf('listRuns')
    await session.selectChat(RUNS_CHAT_A) // the same chat: a catch-up
    expect(countOf('listActivities')).toBe(2)
    expect(placedKeys(session)).toEqual(['turn:1', 'turn:2', 'change:r0'])
    expect(statusCodes(session)).toEqual([])
    expect(callIndex('fetchTurns', turnCall)).toBeLessThan(callIndex('listActivities', activityCall))
    expect(callIndex('listActivities', activityCall)).toBeLessThan(callIndex('listRuns', historyCall))
  })

  it('tries the final activity read three times, keeps what is shown, and lets a later catch-up show the card', async () => {
    const shown = commandCard('k0', after(1, 'run_start'), 'succeeded')
    const chat = await openChat({ activities: { [RUNS_CHAT_A]: [shown] } })
    const { session, data, once, countOf } = chat
    chat.setAnswer('startChatRun', async () => 'r1')
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'answer', null, { sourceRunId: 'r1' }))
    data.activities[RUNS_CHAT_A] = [shown, workChange('r1', after(2))]
    await session.invokeAi()
    const before = countOf('listActivities')
    for (const read of [1, 2, 3]) once('listActivities', async () => { throw conversationRequestError(503, `isolated read ${read}`) })
    await poll() // finished: the lock goes first, then the first read fails
    expect(session.state.runId).toBeNull()
    expect(countOf('listActivities')).toBe(before + 1)
    await poll(FINAL_ACTIVITY_READ_ATTEMPTS - 1)
    expect(countOf('listActivities')).toBe(before + FINAL_ACTIVITY_READ_ATTEMPTS)
    await poll(3)
    expect(countOf('listActivities')).toBe(before + FINAL_ACTIVITY_READ_ATTEMPTS)
    expect(session.state.activities.filter((a) => a.kind !== 'status').map((a) => a.id)).toEqual(['k0'])
    expect(statusCodes(session)).toEqual([])
    expect(session.state.notice).toBeNull()

    await session.selectChat(RUNS_CHAT_A)
    expect(placedKeys(session)).toEqual(['turn:1', 'command:k0', 'turn:2', 'change:r1'])
    expect(statusCodes(session)).toEqual([])
  })

  it('drops an older activity read that answers after a newer one', async () => {
    const { session, data, once, countOf } = await openChat({ activities: { [RUNS_CHAT_A]: [commandCard('k1', after(1, 'run_start'))] } })
    const slowRead = deferred<ConversationActivity[]>()
    once('listActivities', () => slowRead.promise)
    const reads = countOf('listActivities')
    const slow = session.catchUp()
    await settle()
    expect(countOf('listActivities')).toBeGreaterThan(reads)
    data.activities[RUNS_CHAT_A] = [commandCard('k1', after(1, 'run_start'), 'succeeded')]
    await session.catchUp()
    expect(commandStateOf(session, 'k1')).toBe('succeeded')
    slowRead.resolve([commandCard('k1', after(1, 'run_start'))])
    await slow
    expect(commandStateOf(session, 'k1')).toBe('succeeded')
  })

  it('drops a catch-up read that started before a decision answered so the decided card is not set back', async () => {
    const pendingK1 = commandCard('k1', after(1, 'run_start'))
    const { session, once, countOf } = await openChat({ activities: { [RUNS_CHAT_A]: [pendingK1] } })
    const staleRead = deferred<ConversationActivity[]>()
    once('listActivities', () => staleRead.promise)
    const reads = countOf('listActivities')
    const catching = session.catchUp()
    await settle()
    expect(countOf('listActivities')).toBeGreaterThan(reads)
    const freshRead = deferred<ConversationActivity[]>()
    once('listActivities', () => freshRead.promise)
    const deciding = session.decideCommand('k1', 'approve')
    expect(commandStateOf(session, 'k1')).toBe('approving') // the held, optimistic state
    await settle()
    expect(commandStateOf(session, 'k1')).toBe('approved')
    staleRead.resolve([pendingK1])
    await settle()
    expect(commandStateOf(session, 'k1')).toBe('approved')
    freshRead.resolve([{ ...pendingK1, state: 'running' }])
    await deciding
    await catching
    expect(commandStateOf(session, 'k1')).toBe('running')
  })
})

describe('answers for a chat that land after another chat opened', () => {
  it('changes nothing in chat B and locks nothing for answers of chat A that land after B opened', async () => {
    const cmdA = commandCard('kA', after(1, 'run_start'))
    const cmdB = commandCard('kB', after(1, 'run_start'))
    const activitiesRead = deferred<ConversationActivity[]>()
    const { session, once, countOf, callsOf } = await openChat({
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'a')], [RUNS_CHAT_B]: [turn(1, 'user', 'b'), turn(2, 'ai', 'b answer')] },
      activities: { [RUNS_CHAT_A]: [cmdA], [RUNS_CHAT_B]: [cmdB] },
      settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' },
    }, (script) => script.once('listActivities', () => activitiesRead.promise))
    const turnsRead = deferred<TurnsPage>()
    once('fetchTurns', () => turnsRead.promise)
    const catching = session.catchUp()
    await settle()
    const post = deferred<{ turn: ConversationTurn; headSeq: number }>()
    once('postTurn', () => post.promise)
    const sending = session.send('A question')
    await settle()

    await session.selectChat(RUNS_CHAT_B)
    await settle()
    const snapshot = () => ({
      turns: session.state.turns.map((t) => t.seq), activities: session.state.activities.map((a) => a.id),
      head: session.state.headSeq, runId: session.state.runId, pending: session.state.pending.length,
    })
    const before = snapshot()
    expect(before).toEqual({ turns: [1, 2], activities: ['kB'], head: 2, runId: null, pending: 0 })
    activitiesRead.resolve([cmdA, workChange('rA', after(1, 'run_start'))])
    turnsRead.resolve(turnsPage([turn(1, 'user', 'a'), turn(5, 'ai', 'late A', null, { sourceRunId: 'rA' })]))
    post.resolve({ turn: turn(6, 'user', 'A question'), headSeq: 6 })
    await catching
    await sending
    await settle()
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(snapshot()).toEqual(before)
    // The AI run of A's message still starts for A, off screen; B shows nothing of it.
    expect(countOf('startChatRun')).toBe(1)
    expect(callsOf('startChatRun')).toEqual([[RUNS_CHAT_A, expect.any(String), expect.any(String), expect.any(String), 'read_only']])
    expect(session.running.value).toBe(false)
  })

  it('shows only what the new generation of chat A read after A, B and A again', async () => {
    const oldActivities = deferred<ConversationActivity[]>()
    const { session, once } = await openChat({
      activities: { [RUNS_CHAT_A]: [commandCard('kA', after(1, 'run_start'), 'succeeded')] },
    }, (script) => script.once('listActivities', () => oldActivities.promise))
    const oldTurns = deferred<TurnsPage>()
    once('fetchTurns', () => oldTurns.promise)
    const oldCatchUp = session.catchUp()
    await settle()

    await session.selectChat(RUNS_CHAT_B)
    await settle()
    await session.selectChat(RUNS_CHAT_A)
    await settle()
    expect(commandStateOf(session, 'kA')).toBe('succeeded')
    oldActivities.resolve([commandCard('kA', after(1, 'run_start'))])
    oldTurns.resolve(turnsPage([turn(1, 'user', 'start'), turn(9, 'ai', 'old generation reply')]))
    await oldCatchUp
    await settle()
    expect(session.state.activeChatId).toBe(RUNS_CHAT_A)
    expect(commandStateOf(session, 'kA')).toBe('succeeded')
    expect(session.state.turns.map((t) => t.seq)).toEqual([1])
  })

  it.each([true, false])('catches chat A up after a POST that ends following a switch only when A is shown again (back on A %s)', async (back) => {
    const { session, data, once, callsOf } = await openChat()
    const post = deferred<{ turn: ConversationTurn; headSeq: number }>()
    let body = ''
    once('postTurn', (_chatId: string, input: { body: string }) => { body = input.body; return post.promise })
    const sending = session.send('follow-up')
    await settle()
    await session.selectChat(RUNS_CHAT_B)
    await settle()
    if (back) {
      await session.selectChat(RUNS_CHAT_A)
      await settle()
    }
    data.activities[RUNS_CHAT_A] = [commandCard('k9', after(2, 'run_start'))]
    const reads = readsOfChat(callsOf('listActivities'), RUNS_CHAT_A)
    const saved = turn(2, 'user', body)
    data.turns[RUNS_CHAT_A].push(saved)
    post.resolve({ turn: saved, headSeq: 2 })
    await sending
    await settle()
    if (back) {
      expect(readsOfChat(callsOf('listActivities'), RUNS_CHAT_A)).toBe(reads + 1)
      expect(placedKeys(session)).toEqual(['turn:1', 'turn:2', 'command:k9'])
    } else {
      expect(readsOfChat(callsOf('listActivities'), RUNS_CHAT_A)).toBe(reads)
      expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
      expect(session.state.activities).toEqual([])
    }
  })

  it('lets no run line, card, lock or settings reach chat B from a polling tick of chat A that answers after B opened', async () => {
    const chat = await openChat()
    const { session, data, once, countOf } = chat
    let detail = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    const tickRead = deferred<ConversationActivity[]>()
    once('listActivities', () => tickRead.promise)
    const reads = countOf('listActivities')
    await poll() // a running tick, its activity read held
    expect(countOf('listActivities')).toBeGreaterThan(reads)
    await session.selectChat(RUNS_CHAT_B)
    await settle()
    const runReads = countOf('fetchRun')
    const settings = countOf('fetchChatSettings')
    detail = { ...FAILED_RUN, endReason: 'timeout' }
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'late A answer', null, { sourceRunId: 'r1' }))
    tickRead.resolve([commandCard('kA', after(1, 'run_start')), workChange('r1', after(1, 'run_start'))])
    await poll(5)
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(session.state.runId).toBeNull()
    expect(session.running.value).toBe(false)
    expect(session.state.activities).toEqual([])
    expect(session.state.turns.map((t) => t.body)).toEqual(['other chat'])
    expect(countOf('fetchRun')).toBe(runReads)
    expect(countOf('fetchChatSettings')).toBe(settings)
  })

  it('renders nothing in chat B and starts no activity retry for A when a final turn read is held across the switch', async () => {
    const chat = await openChat()
    const { session, once, countOf, callsOf } = chat
    serveRuns(chat, { r1: () => ({ ...FAILED_RUN, endReason: 'timeout' }) })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    const finalRead = deferred<TurnsPage>()
    once('fetchTurns', () => finalRead.promise)
    const turnReads = countOf('fetchTurns')
    await poll() // finished: the final turn read is held
    expect(countOf('fetchTurns')).toBeGreaterThan(turnReads)
    await session.selectChat(RUNS_CHAT_B)
    await settle()
    const aReads = readsOfChat(callsOf('listActivities'), RUNS_CHAT_A)
    const settings = countOf('fetchChatSettings')
    finalRead.resolve(turnsPage([turn(1, 'user', 'start'), turn(2, 'ai', 'A answer', null, { sourceRunId: 'r1' })]))
    await poll(FINAL_ACTIVITY_READ_ATTEMPTS)
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(statusCodes(session)).toEqual([])
    expect(session.state.turns.map((t) => t.body)).toEqual(['other chat'])
    expect(readsOfChat(callsOf('listActivities'), RUNS_CHAT_A)).toBe(aReads)
    expect(countOf('fetchChatSettings')).toBe(settings)
  })
})
