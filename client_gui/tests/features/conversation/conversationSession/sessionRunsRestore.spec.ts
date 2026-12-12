import { describe, expect, it } from 'vitest'
import { ConversationRequestError, type ChatRunState } from '@/features/conversation/api'
import { RUN_HISTORY_INITIAL_LIMIT } from '@/features/conversation/conversationSession'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { createManualSleep, createScriptedSource, openWithManualSleep, startRunsSession } from '@testkit/seed/features/conversation/sessionRunsHarness'
import { RUNS_CHAT_A, RUNS_CHAT_B, LIVE_DETAIL, NORMAL_RUN, RUNS_SCOPE, chatRows, statusCodes } from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const SAVED_REPLY = [turn(1, 'user', 'input'), turn(2, 'ai', 'saved reply', null, { sourceRunId: 'r1' })]
const historyOf = (...items: Array<{ runId: string; docRef: string | null }>) => ({ items, total: items.length, hasMore: false })

describe('adopting a run that is already going when a chat opens', () => {
  it('leaves no false history warning when a listed live run ends its history read before the active adoption', async () => {
    const script = createScriptedSource({
      chats: chatRows(RUNS_CHAT_A),
      turns: { [RUNS_CHAT_A]: SAVED_REPLY },
      runDetails: { r1: { ...NORMAL_RUN, status: 'running' } },
    })
    const time = createManualSleep()
    const active = deferred<string | null>()
    script.once('fetchActiveChatRun', () => active.promise)
    script.once('fetchRun', async () => ({ ...LIVE_DETAIL }))
    script.setAnswer('fetchRun', async () => NORMAL_RUN)
    const session = await startRunsSession(script, { sleep: time.sleep })
    expect(script.callsOf('fetchRun')).toContainEqual(['r1'])
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    active.resolve('r1')
    await settle()
    await time.tick()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(script.countOf('startChatRun')).toBe(0)
  })

  it('tracks a running run through the exact active chat membership and then its finished detail', async () => {
    const { session, time, once, countOf } = await openWithManualSleep({ activeRun: 'r1', turns: { [RUNS_CHAT_A]: SAVED_REPLY } })
    once('fetchRun', async () => ({ ...LIVE_DETAIL }))
    once('fetchRun', async () => ({ ...LIVE_DETAIL }))
    await time.tick(); await time.tick()
    expect(session.state.runId).toBe('r1')
    expect(countOf('fetchActiveChatRun')).toBe(2) // the open and one authoritative proof
    expect(statusCodes(session)).toEqual([])
    await time.tick()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('startChatRun')).toBe(0)
  })

  it.each(['ended-between-reads', 'network', 'different-active'] as const)('keeps the lock and reads no turns while live membership is unproven (%s) until the finished detail arrives', async (race) => {
    const { session, time, once, forget, countOf } = await openWithManualSleep({ activeRun: 'r1', turns: { [RUNS_CHAT_A]: SAVED_REPLY } })
    forget('fetchTurns')
    once('fetchRun', async () => ({ ...LIVE_DETAIL }))
    if (race === 'network') once('fetchActiveChatRun', async () => { throw new Error('isolated active query failed') })
    else once('fetchActiveChatRun', async () => (race === 'different-active' ? 'another-run' : null))
    await time.tick()
    expect(session.state.runId).toBe('r1')
    expect(countOf('fetchTurns')).toBe(0)
    expect(statusCodes(session)).toEqual([])
    await time.tick()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('startChatRun')).toBe(0)
  })
})

describe('restoring the outcome of past runs on a fresh session', () => {
  it('keeps tracking a run adopted after a reload from running to finished without another start', async () => {
    const { session, data, time, once, countOf } = await openWithManualSleep({ activeRun: 'r1' })
    once('fetchRun', async () => ({ ...NORMAL_RUN, status: 'running', outcome: null, exitCode: null }))
    await time.tick()
    expect(session.state.runId).toBe('r1')
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'saved before exit', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('startChatRun')).toBe(0)
  })

  it('never overwrites the active run lock while restoring older completed runs', async () => {
    const { session, countOf, callsOf } = await openWithManualSleep({ activeRun: 'live', runDetails: { old: { ...NORMAL_RUN, runId: 'old' } } })
    expect(session.state.runId).toBe('live')
    expect(countOf('startChatRun')).toBe(0)
    expect(callsOf('fetchRun')).toContainEqual(['old'])
    expect(callsOf('fetchRun')).not.toContainEqual(['live'])
  })

  it('keeps the remote failure diagnostics next to a partial reply without a no-reply label', async () => {
    const failure = { cause: 'workdir_missing', workdir: '/isolated/job', message: 'isolated missing path', detail: 'isolated failed connection' }
    const result = { ...NORMAL_RUN, endReason: 'all_providers_failed', outcome: 'none', exitCode: null, succeeded: false, failure } as ChatRunState
    const { session, data, time } = await openWithManualSleep({}, result)
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'partial reply', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual(['run_failed', 'remote_workdir_missing'])
    expect(session.state.activities.find((a) => a.kind === 'status' && a.code === 'remote_workdir_missing')?.text).toContain('/isolated/job')
    expect(session.state.turns.at(-1)?.body).toBe('partial reply')
  })

  it('keeps a failed history detail lookup uncertain and repairs it on the next catch-up', async () => {
    const { session, setAnswer, once, countOf } = await openWithManualSleep()
    setAnswer('listRuns', async () => historyOf({ runId: 'r1', docRef: RUNS_CHAT_A }))
    once('fetchRun', async () => { throw new ConversationRequestError('isolated forbidden', 403, 'permission_denied') })
    const output = consoleCapture(['warn'])
    await session.selectChat(RUNS_CHAT_A)
    expect(statusCodes(session)).toEqual([])
    expect(output.entries).toContainEqual({ level: 'warn', args: [expect.stringContaining('r1')] })
    await session.catchUp()
    expect(statusCodes(session)).toEqual(['run_no_reply'])
    expect(countOf('startChatRun')).toBe(0)
  })

  it.each([
    ['partial-timeout', 'timeout', 'none', null, 'partial reply', 'run_failed'],
    ['empty-failure', 'all_providers_failed', 'none', null, '', 'run_no_reply'],
    ['cancelled', 'cancelled', 'none', null, 'partial reply', 'run_cancelled'],
    ['normal', 'exited', 'complete', 0, 'normal reply', null],
  ])('keeps the %s judgment through reloads, chat and Flow switches with the stored data unchanged', async (_name, endReason, outcome, exitCode, body, expected) => {
    const savedTurns = [turn(1, 'user', 'isolated input'), ...(body ? [turn(2, 'ai', String(body), null, { sourceRunId: 'r1' })] : [])]
    const init = {
      turns: { [RUNS_CHAT_A]: savedTurns },
      runDetails: { r1: { ...NORMAL_RUN, actionScope: null, endReason: String(endReason), outcome: String(outcome), exitCode: exitCode as number | null } },
      activities: { [RUNS_CHAT_A]: [{ kind: 'command' as const, id: 'stored-cmd', runId: 'r1', command: 'isolated fixture', createdAt: null, state: 'succeeded' as const,
        exitCode: 0, anchor: { seq: 1, position: 'after' as const, state: 'reply' as const } }] },
    }
    const before = JSON.stringify(init)
    const script = createScriptedSource({ chats: chatRows(), ...init })
    script.setAnswer('listChats', async (scope: { groupId: string }) => script.data.chats.filter((chat) => chat.id.startsWith(`${scope.groupId}.`)))
    const shown = expected ? [expected] : []
    for (let reload = 0; reload < 2; reload += 1) {
      const session = await startRunsSession(script)
      expect(statusCodes(session)).toEqual(shown)
      expect(session.running.value).toBe(false)
      await session.selectChat(RUNS_CHAT_B); await session.selectChat(RUNS_CHAT_A); await settle()
      expect(statusCodes(session)).toEqual(shown)
      await session.setScope({ projectId: 'q', groupId: 'q.m.0001' }); await settle()
      expect(session.state.activeChatId).toBeNull()
      expect(session.state.turns).toEqual([])
      expect(statusCodes(session)).toEqual([])
      await session.setScope(RUNS_SCOPE); await settle()
      expect(statusCodes(session)).toEqual(shown)
      await session.catchUp()
      expect(statusCodes(session)).toEqual(shown)
      expect(new Set(session.state.activities.map((a) => a.id)).size).toBe(session.state.activities.length)
      session.dispose()
    }
    expect(JSON.stringify(init)).toBe(before)
    expect(script.countOf('startChatRun')).toBe(0)
    expect(script.countOf('postTurn')).toBe(0)
    expect(script.countOf('decideCommand')).toBe(0)
    expect(script.data.activities[RUNS_CHAT_A][0]).toEqual(init.activities[RUNS_CHAT_A][0])
  })

  it('finds a completed empty failure from the run list with no turn, activity or active run', async () => {
    const failed = { ...NORMAL_RUN, endReason: 'worker_error', outcome: 'none' }
    const { session, countOf } = await openWithManualSleep({ turns: { [RUNS_CHAT_A]: [] }, runDetails: { r1: failed } }, failed)
    expect(statusCodes(session)).toEqual(['run_no_reply'])
    expect(countOf('startChatRun')).toBe(0)
    expect(countOf('fetchActiveChatRun')).toBe(1)
  })

  it('ignores run list items of other chats and keeps the failures of different runs across activity re-reads', async () => {
    const { session, callsOf } = await openWithManualSleep({
      runDetails: { r1: { ...NORMAL_RUN }, foreign: { ...NORMAL_RUN, runId: 'foreign', docRef: RUNS_CHAT_B }, r2: { ...NORMAL_RUN, runId: 'r2' } },
    })
    expect(callsOf('fetchRun').map((call) => call[0])).toEqual(['r1', 'r2'])
    expect(statusCodes(session)).toEqual(['run_no_reply', 'run_no_reply'])
    await session.catchUp(); await session.catchUp()
    expect(statusCodes(session)).toEqual(['run_no_reply', 'run_no_reply'])
    expect(new Set(session.state.activities.map((a) => a.id)).size).toBe(2)
  })

  it.each(['403', 'network', 'truncated'] as const)('treats a %s run history as unconfirmed and repairs it on the next read of the same chat', async (failure) => {
    const { session, setAnswer, callsOf, countOf } = await openWithManualSleep()
    if (failure === 'truncated') setAnswer('listRuns', async () => ({ items: [], total: 300, hasMore: true }))
    else setAnswer('listRuns', async () => { throw new ConversationRequestError('isolated failure', failure === '403' ? 403 : null, null) })
    const output = consoleCapture(['warn'])
    await session.selectChat(RUNS_CHAT_B); await session.selectChat(RUNS_CHAT_A); await settle()
    expect(statusCodes(session)).toEqual([])
    expect(output.entries).toContainEqual({ level: 'warn', args: [expect.stringContaining(RUNS_CHAT_A)] })
    if (failure === 'truncated') expect(callsOf('listRuns').at(-1)?.[1]).toBe(RUN_HISTORY_INITIAL_LIMIT)
    setAnswer('listRuns', async () => historyOf({ runId: 'r1', docRef: RUNS_CHAT_A }))
    await session.selectChat(RUNS_CHAT_A)
    expect(statusCodes(session)).toEqual(['run_no_reply'])
    expect(countOf('startChatRun')).toBe(0)
  })

  it('reads every listed history detail without a cap and drops a delayed list that belongs to the old chat', async () => {
    const { session, setAnswer, forget, once, countOf } = await openWithManualSleep()
    setAnswer('listRuns', async () => historyOf(...Array.from({ length: 100 }, (_, i) => ({ runId: `history-${i}`, docRef: RUNS_CHAT_A }))))
    forget('fetchRun')
    await session.selectChat(RUNS_CHAT_A)
    expect(countOf('fetchRun')).toBe(100)
    expect(statusCodes(session)).not.toContain('run_history_unconfirmed')
    const list = deferred<ReturnType<typeof historyOf>>()
    once('listRuns', () => list.promise)
    const old = session.catchUp()
    await settle()
    await session.selectChat(RUNS_CHAT_B); await settle()
    list.resolve(historyOf({ runId: 'r1', docRef: RUNS_CHAT_A }))
    await old
    expect(session.state.activeChatId).toBe(RUNS_CHAT_B)
    expect(statusCodes(session)).toEqual([])
  })
})
