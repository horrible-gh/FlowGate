import { describe, expect, it } from 'vitest'
import type { ChatRunState } from '@/features/conversation/api'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openWithManualSleep } from '@testkit/seed/features/conversation/sessionRunsHarness'
import { RUNS_CHAT_A, NORMAL_RUN, statusCodes, statusLines } from '@testkit/seed/features/conversation/sessionRunsFixtures'

describe('the server assessment of a finished run and its status line', () => {
  it.each([null, 0])('accepts a server-confirmed success with exit code %s and keeps the reply', async (exitCode) => {
    const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, exitCode, succeeded: true })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'API or CLI answer', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual([])
    expect(session.state.runId).toBeNull()
    expect(session.timeline.value.map((item) => item.key)).toEqual(['turn:1', 'turn:2'])
  })

  it.each([undefined, null])('keeps the exit-code rule when the server leaves succeeded %s', async (succeeded) => {
    for (const exitCode of [0, null]) {
      const result = { ...NORMAL_RUN, exitCode, ...(succeeded === undefined ? {} : { succeeded }) }
      const { session, data, time } = await openWithManualSleep({}, result)
      await session.invokeAi()
      data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'legacy answer', null, { sourceRunId: 'r1' }))
      await time.tick()
      expect(statusCodes(session)).toEqual(exitCode === 0 ? [] : ['run_result_unconfirmed'])
      expect(session.state.runId).toBeNull()
    }
  })

  it('does not fall back to the legacy success rule when the server says succeeded is false', async () => {
    const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, succeeded: false })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'not confirmed by server', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
  })

  it.each([
    ['all_providers_failed', null], ['worker_error', null], ['timeout', null], ['exited', 1],
  ])('keeps the end reason %s with exit code %s as a danger line whatever the server says about success', async (endReason, exitCode) => {
    for (const succeeded of [false, true]) {
      for (const hasBody of [false, true]) {
        const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, endReason: String(endReason), exitCode: exitCode as number | null, succeeded })
        await session.invokeAi()
        if (hasBody) data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'partial body', null, { sourceRunId: 'r1' }))
        await time.tick()
        expect(statusLines(session)).toMatchObject([{ code: hasBody ? 'run_failed' : 'run_no_reply', tone: 'danger', runId: 'r1' }])
        expect(session.state.runId).toBeNull()
      }
    }
  })

  it.each([
    ['exited', 'partial'], ['user_paused', 'complete'],
  ])('keeps the warning of a denied success with end reason %s and outcome %s', async (endReason, outcome) => {
    const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, endReason, outcome, succeeded: false })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'saved partial answer', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    expect(session.state.activities.find((a) => a.kind === 'status')?.tone).toBe('warning')
  })

  it('keeps the lock after a reply that came before completion until the API success arrives', async () => {
    const { session, data, time, once } = await openWithManualSleep({}, { ...NORMAL_RUN, exitCode: null, succeeded: true })
    once('fetchRun', async () => ({ ...NORMAL_RUN, status: 'running', endReason: null, outcome: null, exitCode: null }))
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'saved before finish', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual([])
    expect(session.state.runId).toBe('r1')
    expect(session.running.value).toBe(true)
    // The one run-in-progress line stays after the early reply until the run ends.
    expect(session.timeline.value.map((item) => item.key)).toEqual(['turn:1', 'turn:2', 'status:local-status-run-running'])
    await time.tick()
    expect(statusCodes(session)).toEqual([])
    expect(session.state.runId).toBeNull()
  })

  it('replaces one run result on poll, restore and catch-up, then removes it once the server confirms success', async () => {
    const { session, data, time, setAnswer } = await openWithManualSleep({}, { ...NORMAL_RUN, exitCode: null, succeeded: false })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'saved answer', null, { sourceRunId: 'r1' }))
    await time.tick()
    const id = `local-status-run:${encodeURIComponent(RUNS_CHAT_A)}:r1:result`
    for (let repeat = 0; repeat < 3; repeat += 1) {
      await session.catchUp()
      expect(session.state.activities.map((a) => a.id)).toEqual([id])
      expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    }
    setAnswer('fetchRun', async () => ({ ...NORMAL_RUN, exitCode: null, succeeded: true }))
    await session.catchUp()
    expect(statusCodes(session)).toEqual([])
    expect(session.timeline.value.map((item) => item.key)).toEqual(['turn:1', 'turn:2'])
  })

  it('keeps separate failures across repeated restoration next to a successful API run', async () => {
    const runs: Record<string, ChatRunState> = {
      rA: { ...NORMAL_RUN, runId: 'rA', endReason: 'worker_error', succeeded: false },
      rB: { ...NORMAL_RUN, runId: 'rB', endReason: 'all_providers_failed', succeeded: false },
      rC: { ...NORMAL_RUN, runId: 'rC', exitCode: null, succeeded: true },
    }
    const { session, setAnswer } = await openWithManualSleep({
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'input'), ...Object.keys(runs).map((id, i) => turn(i + 2, 'ai', id, null, { sourceRunId: id }))] },
      runDetails: runs,
    })
    setAnswer('fetchRun', async (runId: string) => runs[runId])
    for (let repeat = 0; repeat < 3; repeat += 1) {
      await session.catchUp()
      const statuses = statusLines(session)
      expect(statuses).toHaveLength(2)
      expect(statuses).toMatchObject([
        { runId: 'rA', tone: 'danger', code: 'run_failed' },
        { runId: 'rB', tone: 'danger', code: 'run_failed' },
      ])
      expect(new Set(statuses.map((a) => a.id)).size).toBe(2)
      expect(session.state.runId).toBeNull()
    }
  })
})
