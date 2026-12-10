import { describe, expect, it } from 'vitest'
import type { ChatRunState } from '@/features/conversation/api'
import { CATCHUP_MAX_ROUNDS } from '@/features/conversation/conversationSession'
import type { ChatSettings, TurnsPage } from '@/features/conversation/types'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openWithManualSleep } from '@testkit/seed/features/conversation/sessionRunsHarness'
import { RUNS_CHAT_A, RUNS_CHAT_B, NORMAL_RUN, RUNS_SCOPE, statusCodes, turnsPage } from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const afterSeqOf = (calls: unknown[][]) => calls.map((call) => (call[1] as { afterSeq?: number }).afterSeq)

describe('the final turn read after a run ends', () => {
  it('reads all pages from seq zero and finds several own turns before the saved read position', async () => {
    const { session, time, setAnswer, forget, callsOf } = await openWithManualSleep()
    forget('fetchTurns')
    setAnswer('fetchTurns', async (_chatId: string, query: { afterSeq?: number }) => query.afterSeq === 0
      ? turnsPage([turn(1, 'user', 'input'), turn(2, 'ai', 'part one', null, { sourceRunId: 'r1' })], 2)
      : query.afterSeq === 2 ? turnsPage([turn(3, 'ai', 'part two', null, { sourceRunId: 'r1' })], 3) : turnsPage())
    await session.invokeAi(); await time.tick()
    expect(afterSeqOf(callsOf('fetchTurns'))).toEqual([0, 2, 3])
    expect(session.state.turns.map((t) => t.seq)).toEqual([1, 2, 3])
    expect(statusCodes(session)).toEqual([])
  })

  it('needs only the final tail for a known reply in a long chat, not the unrelated old pages', async () => {
    const { session, time, setAnswer, forget, callsOf } = await openWithManualSleep({
      activeRun: 'r1',
      turns: { [RUNS_CHAT_A]: [turn(1200, 'ai', 'already stored', null, { sourceRunId: 'r1' }), turn(1201, 'user', 'later input')] },
    })
    forget('fetchTurns')
    setAnswer('fetchTurns', async () => turnsPage())
    await time.tick()
    expect(afterSeqOf(callsOf('fetchTurns'))).toEqual([1201])
    expect(statusCodes(session)).toEqual([])
    expect(session.state.turns[0].sourceRunId).toBe('r1')
  })

  it('reports a cursor still retained at the round cap as unconfirmed, never as an absent reply', async () => {
    const { session, time, setAnswer, forget, countOf } = await openWithManualSleep()
    forget('fetchTurns')
    setAnswer('fetchTurns', async (_chatId: string, query: { afterSeq: number }) => turnsPage([], query.afterSeq + 1))
    await session.invokeAi(); await time.tick()
    expect(countOf('fetchTurns')).toBe(CATCHUP_MAX_ROUNDS)
    expect(statusCodes(session)).toEqual(['run_query_unconfirmed'])
    expect(session.running.value).toBe(false)
  })

  it('ends a read whose cursor does not advance without retrying forever', async () => {
    const { session, time, setAnswer, forget, countOf } = await openWithManualSleep()
    forget('fetchTurns')
    setAnswer('fetchTurns', async () => turnsPage([], 0))
    await session.invokeAi(); await time.tick()
    expect(countOf('fetchTurns')).toBe(1)
    expect(statusCodes(session)).toEqual(['run_query_unconfirmed'])
  })
})

describe('answers that arrive after the chat, the Flow or the session moved on', () => {
  it.each(['chat', 'group', 'dispose'] as const)('discards the final read retries after a %s transition', async (change) => {
    const { session, time, once, forget, countOf } = await openWithManualSleep()
    forget('fetchTurns')
    once('fetchTurns', async () => { throw new Error('blip') })
    await session.invokeAi(); await time.tick()
    expect(countOf('fetchTurns')).toBe(1)
    if (change === 'chat') await session.selectChat(RUNS_CHAT_B)
    else if (change === 'group') await session.setScope({ projectId: 'q', groupId: 'q.m.0001' })
    else session.dispose()
    const reads = countOf('fetchTurns')
    await time.tick(); await time.tick()
    expect(countOf('fetchTurns')).toBe(reads)
    expect(statusCodes(session)).not.toContain('run_no_reply')
    expect(countOf('postTurn')).toBe(0)
  })

  it('applies no body, status or settings from a delayed run answer that belongs to another chat', async () => {
    const { session, time, once, countOf } = await openWithManualSleep()
    const answer = deferred<ChatRunState>()
    once('fetchRun', () => answer.promise)
    await session.invokeAi(); await time.tick()
    await session.selectChat(RUNS_CHAT_B); await settle()
    const settings = countOf('fetchChatSettings')
    answer.resolve({ ...NORMAL_RUN, endReason: 'timeout' }); await settle()
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(session.state.turns).toEqual([])
    expect(statusCodes(session)).toEqual([])
    expect(countOf('fetchChatSettings')).toBe(settings)
  })

  it.each([{ docRef: RUNS_CHAT_B }, { docRef: null }, { runId: 'wrong-id' }, { actionScope: 'new' }, { groupId: 'q.m.0001' }])('rejects the mismatched run detail %j as unconfirmed without reading turns', async (wrong) => {
    const { session, time, setAnswer, forget, countOf } = await openWithManualSleep()
    setAnswer('fetchRun', async () => ({ ...NORMAL_RUN, ...wrong, endReason: 'timeout' }))
    forget('fetchTurns')
    await session.invokeAi(); await time.tick()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    expect(countOf('fetchTurns')).toBe(0)
    expect(session.running.value).toBe(false)
  })

  it('does not let a settings re-read for an old confirmed reply change the newly selected chat', async () => {
    const { session, data, time, once } = await openWithManualSleep()
    const answer = deferred<ChatSettings>()
    once('fetchChatSettings', () => answer.promise)
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'confirmed reply', null, { sourceRunId: 'r1' }))
    await time.tick()
    await session.selectChat(RUNS_CHAT_B); await settle()
    expect(session.state.settings.sourceAccessMode).toBe('read_only')
    answer.resolve({ ...data.settings, sourceAccessScope: RUNS_SCOPE, sourceAccessMode: 'edit' })
    await settle()
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(session.state.settings.sourceAccessMode).toBe('read_only')
  })

  it('drops a final read that resolves after a chat change before merging it', async () => {
    const { session, time, once } = await openWithManualSleep()
    const answer = deferred<TurnsPage>()
    once('fetchTurns', () => answer.promise)
    await session.invokeAi(); await time.tick()
    await session.selectChat(RUNS_CHAT_B); await settle()
    answer.resolve(turnsPage([turn(2, 'ai', 'old chat body', null, { sourceRunId: 'r1' })])); await settle()
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(session.state.turns).toEqual([])
    expect(statusCodes(session)).toEqual([])
  })
})
