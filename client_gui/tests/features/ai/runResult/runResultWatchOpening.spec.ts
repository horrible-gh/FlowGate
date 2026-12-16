import { describe, expect, it, vi } from 'vitest'
import { settle } from '@testkit/time/settle'
import { createRunResultWatch, readFailureKind, RUN_RESULT_RETRY } from '@/features/ai/runResult/runResultWatch'
import {
  failed, httpError, idle, networkError, result, running, timers, waiting,
} from '@testkit/seed/features/ai/runResultWatchFixtures'

describe('when the result window opens', () => {
  it('a completed command opens the window once', async () => {
    const load = vi.fn(async () => result())
    const watch = createRunResultWatch({ load })
    watch.arm('f', idle(4))
    watch.observe('f', running(6))
    expect(load).not.toHaveBeenCalled()
    watch.observe('f', idle(9))
    await settle()
    expect(watch.state.resultOpen).toBe(true)
    expect(watch.state.seq).toBe(1)
    expect(Object.keys(watch.pending)).toEqual([])
    watch.observe('f', idle(10))
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('waiting (continues) keeps the watch with no window, then the completed end opens it once', async () => {
    const answers = [waiting({ end_seq: 6 }), result({ end_seq: 12 })]
    const load = vi.fn(async () => answers.shift()!)
    const watch = createRunResultWatch({ load })
    watch.arm('f', idle(4))
    watch.observe('f', idle(6))
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])
    watch.observe('f', running(8))
    watch.observe('f', idle(12))
    await settle()
    expect(load).toHaveBeenLastCalledWith('run_1', 5)
    expect(watch.state.resultOpen).toBe(true)
    expect(watch.state.seq).toBe(1)
  })

  it('a stopped command ends the watch with no window', async () => {
    const watch = createRunResultWatch({ load: vi.fn(async () => result({ state: 'stopped', idle_reason: 'stopped' })) })
    watch.arm('f', idle(4))
    watch.observe('f', idle(7))
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual([])
  })
})

describe('a read that fails keeps the watch and reads the same sequence again', () => {
  it('one 5xx or network failure, then the same read again succeeds: one window', async () => {
    for (const error of [httpError(503), networkError()]) {
      const clock = timers()
      const answers: (() => Promise<any>)[] = [async () => { throw error }, async () => result()]
      const load = vi.fn((..._args: unknown[]) => answers.shift()!())
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(9))
      await settle()
      expect(Object.keys(watch.pending)).toEqual(['f'])                      // not dropped
      expect(watch.state.resultOpen).toBe(false)
      expect(clock.live()).toHaveLength(1)
      expect(clock.live()[0].ms).toBe(RUN_RESULT_RETRY.delayMs(1))
      watch.observe('f', idle(9))                                            // the same run again: the retry reads it
      expect(load).toHaveBeenCalledTimes(1)
      await clock.runNext()
      expect(load).toHaveBeenCalledTimes(2)
      expect(load.mock.calls[1]).toEqual(load.mock.calls[0])                 // the same read: run_1, latest
      expect(watch.state.resultOpen).toBe(true)
      expect(watch.state.seq).toBe(1)
      expect(Object.keys(watch.pending)).toEqual([])
    }
  })

  it('the same sequence is read again by its command seq once the command is known', async () => {
    const clock = timers()
    const answers: (() => Promise<any>)[] = [async () => waiting({ end_seq: 6 }), async () => { throw httpError(502) },
      async () => failed({ end_seq: 11 })]
    const load = vi.fn((..._args: unknown[]) => answers.shift()!())
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', idle(4))
    watch.observe('f', idle(6))
    await settle()
    watch.observe('f', idle(11))
    await settle()
    expect(load.mock.calls[1]).toEqual(['run_1', 5])
    await clock.runNext()
    expect(load.mock.calls[2]).toEqual(['run_1', 5])
    expect(watch.state.result?.state).toBe('failed')
    expect(watch.state.seq).toBe(1)
  })

  it('past the retry limit the watch stalls, then a newer run or a resync reads it once more', async () => {
    for (const how of ['newer', 'resync'] as const) {
      const clock = timers()
      let fail = true
      const load = vi.fn(async (..._args: unknown[]) => {
        if (fail) throw networkError()
        return result()
      })
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(9))
      await settle()
      while (clock.live().length > 0) await clock.runNext()
      expect(load).toHaveBeenCalledTimes(1 + RUN_RESULT_RETRY.limit)        // bounded: first read + limit retries
      expect(clock.queue.map((e) => e.ms)).toEqual([1000, 2000, 4000])      // backing off
      expect(watch.pending.f.stalled).toBe(true)
      expect(Object.keys(watch.pending)).toEqual(['f'])
      for (let i = 0; i < 3; i += 1) watch.observe('f', idle(9))            // the same run: nothing by itself
      await settle()
      expect(load).toHaveBeenCalledTimes(1 + RUN_RESULT_RETRY.limit)
      expect(clock.live()).toHaveLength(0)
      fail = false
      if (how === 'newer') watch.observe('f', idle(10))
      else watch.recheck('f', idle(9))                                       // the run read again after a reconnect
      await settle()
      expect(load).toHaveBeenCalledTimes(2 + RUN_RESULT_RETRY.limit)
      expect(watch.state.resultOpen).toBe(true)
      expect(watch.state.seq).toBe(1)
    }
  })

  it('a recheck that fails again stalls again with no timer of its own', async () => {
    const clock = timers()
    const load = vi.fn(async (..._args: unknown[]) => { throw httpError(500) })
    const watch = createRunResultWatch({ load, schedule: clock.schedule, retry: { limit: 1, delayMs: () => 10 } })
    watch.arm('f', idle(4))
    watch.observe('f', idle(9))
    await settle()
    await clock.runNext()
    expect(watch.pending.f.stalled).toBe(true)
    watch.recheck('f', idle(9))
    await settle()
    expect(load).toHaveBeenCalledTimes(3)
    expect(watch.pending.f.stalled).toBe(true)
    expect(clock.live()).toHaveLength(0)
  })

  it('a gone command (404) or a refused read (401 or 403) ends the watch at once: no window, no retry', async () => {
    for (const status of [404, 403, 401]) {
      const clock = timers()
      const load = vi.fn(async (..._args: unknown[]) => { throw httpError(status) })
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(9))
      await settle()
      expect(Object.keys(watch.pending)).toEqual([])
      expect(watch.state.resultOpen).toBe(false)
      expect(clock.queue).toHaveLength(0)
      watch.observe('f', idle(10))
      expect(load).toHaveBeenCalledTimes(1)
    }
  })

  it('the failure kinds: 404, 401 and 403 are final; network, 5xx, 408, 429 and no status are passing', () => {
    expect([404, 401, 403].map((status) => readFailureKind(httpError(status)))).toEqual(['final', 'final', 'final'])
    expect([500, 502, 503, 408, 429].map((status) => readFailureKind(httpError(status)))).toEqual(Array(5).fill('passing'))
    expect(readFailureKind(networkError())).toBe('passing')
    expect(readFailureKind(new Error('x'))).toBe('passing')
    expect(readFailureKind(null)).toBe('passing')
  })

  it('the retry timer goes with its watch: forget, clear, the next command and dispose', async () => {
    for (const end of ['forget', 'clear', 'arm', 'dispose'] as const) {
      const clock = timers()
      const load = vi.fn(async (..._args: unknown[]) => { throw httpError(503) })
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(9))
      await settle()
      expect(clock.live()).toHaveLength(1)
      if (end === 'forget') watch.forget('f')
      else if (end === 'clear') watch.clear()
      else if (end === 'arm') watch.arm('f', idle(9))
      else watch.dispose()
      expect(clock.live()).toHaveLength(0)
    }
  })
})
