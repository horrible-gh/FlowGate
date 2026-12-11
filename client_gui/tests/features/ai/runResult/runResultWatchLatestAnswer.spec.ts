import { describe, expect, it, vi } from 'vitest'
import { settle } from '@testkit/time/settle'
import { createRunResultWatch } from '@/features/ai/runResult/runResultWatch'
import {
  deferredLoad, failed, httpError, idle, lateTimers, networkError, result, running, timers, waiting,
} from '@testkit/seed/features/ai/runResultWatchFixtures'

describe('a result is taken only while it is still the command\'s latest word', () => {
  it('a failure shown and closed, then the same command completing, opens no other window', async () => {
    const answers = [failed(), result({ end_seq: 15 })]
    const load = vi.fn(async () => answers.shift()!)
    const watch = createRunResultWatch({ load })
    watch.arm('f', idle(4))
    watch.observe('f', idle(9))
    await settle()
    expect(watch.state.result?.state).toBe('failed')
    watch.closeResult()
    watch.observe('f', running(12))
    watch.observe('f', idle(15))
    await settle()
    expect(load).toHaveBeenCalledTimes(1)
    expect(watch.state.resultOpen).toBe(false)
    expect(watch.state.seq).toBe(1)
  })

  it('a past failure that answers after the run went on again opens nothing; the next idle read decides', async () => {
    for (const final of ['completed', 'failed'] as const) {
      const { load, calls } = deferredLoad()
      const watch = createRunResultWatch({ load })
      watch.arm('f', idle(1))
      watch.observe('f', idle(2))                                            // idle #2: the read starts
      expect(calls).toHaveLength(1)
      watch.observe('f', running(3))                                         // the Q&A answered: running #3
      calls[0].resolve(failed({ end_seq: 2 }))                               // ... then the old failure arrives
      await settle()
      expect(watch.state.resultOpen).toBe(false)
      expect(Object.keys(watch.pending)).toEqual(['f'])
      expect(watch.pending.f.latestSeq).toBe(3)
      expect(watch.pending.f.latestStatus).toBe('running')
      watch.observe('f', idle(7))                                            // idle again: read the command again
      expect(calls).toHaveLength(2)
      expect(calls[1].args).toEqual(['run_1', 5])
      calls[1].resolve(final === 'completed' ? result({ end_seq: 7 }) : failed({ end_seq: 2 }))
      await settle()
      expect(watch.state.result?.state).toBe(final)                          // the real end, or the stable failure
      expect(watch.state.seq).toBe(1)
      expect(Object.keys(watch.pending)).toEqual([])
    }
  })

  it('an idle run waiting for its read is dropped once the run goes on past it', async () => {
    const { load, calls } = deferredLoad()
    const watch = createRunResultWatch({ load })
    watch.arm('f', idle(1))
    watch.observe('f', idle(2))
    watch.observe('f', idle(3))                                              // queued while #2 is read
    watch.observe('f', running(4))                                           // ... the run went on past it
    calls[0].resolve(failed({ end_seq: 2 }))
    await settle()
    expect(calls).toHaveLength(1)                                            // #3 is not read
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])
  })

  it('an answer of another command or another run is never taken', async () => {
    const answers = [waiting({ end_seq: 6 }), result({ command_seq: 7, end_seq: 9 }), result({ run_id: 'run_x', end_seq: 10 }),
      result({ end_seq: 11 })]
    const load = vi.fn(async () => answers.shift()!)
    const clock = timers()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', idle(4))
    watch.observe('f', idle(6))
    await settle()
    expect(watch.pending.f.commandSeq).toBe(5)
    watch.observe('f', idle(9))
    await settle()
    expect(watch.state.resultOpen).toBe(false)                               // command 7's answer
    watch.observe('f', idle(10))
    await settle()
    expect(watch.state.resultOpen).toBe(false)                               // run_x's answer
    expect(Object.keys(watch.pending)).toEqual(['f'])
    watch.observe('f', idle(11))
    await settle()
    expect(watch.state.resultOpen).toBe(true)                                // its own
    expect(watch.state.result?.commandSeq).toBe(5)
  })

  it('before the command is known, an answer of another run than the one read is not taken', async () => {
    const answers = [result({ run_id: 'run_x' }), result()]
    const load = vi.fn(async () => answers.shift()!)
    const clock = timers()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', null)
    watch.observe('f', idle(3))
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(watch.pending.f.commandSeq).toBeNull()
    watch.observe('f', idle(4))
    await settle()
    expect(watch.state.result?.runId).toBe('run_1')
  })
})

describe('a retry, an answer not taken and another run never open a past window', () => {
  it('the run going on while a retry waits holds the retry; the next idle run reads and a stable end shows once', async () => {
    for (const final of ['completed', 'failed'] as const) {
      const clock = timers()
      const { load, calls } = deferredLoad()
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(9))
      calls[0].reject(httpError(503))
      await settle()
      expect(clock.live()).toHaveLength(1)                                   // the retry of idle #9 waits
      watch.observe('f', running(10))                                        // the Q&A answered: running #10
      expect(clock.live()).toHaveLength(0)                                   // held: idle #9 is a past run now
      clock.queue[0].run()                                                   // even a callback that still runs reads nothing
      await settle()
      expect(calls).toHaveLength(1)
      expect(watch.state.resultOpen).toBe(false)
      expect(Object.keys(watch.pending)).toEqual(['f'])
      watch.observe('f', idle(9))                                            // a late copy of idle #9: still a past run
      expect(calls).toHaveLength(1)
      watch.observe('f', idle(12))                                           // the next idle run reads
      expect(calls).toHaveLength(2)
      expect(calls[1].args).toEqual(['run_1'])
      calls[1].resolve(final === 'completed' ? result({ end_seq: 12 }) : failed({ end_seq: 12 }))
      await settle()
      expect(watch.state.result?.state).toBe(final)                          // the real end, or the stable failure, once
      expect(watch.state.seq).toBe(1)
      expect(Object.keys(watch.pending)).toEqual([])
      expect(clock.live()).toHaveLength(0)
    }
  })

  it('a timer firing just after the run went on opens nothing from an old failure', async () => {
    const clock = lateTimers()
    const { load, calls } = deferredLoad()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', idle(4))
    watch.observe('f', idle(9))
    calls[0].reject(httpError(503))
    await settle()
    expect(clock.queue).toHaveLength(1)
    watch.observe('f', running(10))
    clock.queue[0]()                                                         // the timer fires right after the run went on
    await settle()
    expect(calls).toHaveLength(1)                                            // no read of the old idle #9
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])
    watch.observe('f', idle(14))
    calls[1].resolve(failed({ end_seq: 14 }))
    await settle()
    expect(watch.state.result?.state).toBe('failed')
    expect(watch.state.seq).toBe(1)
  })

  it('the run going on while the failing read is still out schedules no retry at all', async () => {
    const clock = timers()
    const { load, calls } = deferredLoad()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', idle(4))
    watch.observe('f', idle(9))
    watch.observe('f', running(10))
    calls[0].reject(networkError())
    await settle()
    expect(clock.queue).toHaveLength(0)
    expect(watch.pending.f.stalled).toBe(false)
    watch.observe('f', idle(11))
    expect(calls).toHaveLength(2)
    calls[1].resolve(result({ end_seq: 11 }))
    await settle()
    expect(watch.state.result?.state).toBe('completed')
  })

  it('an answer of another command or run leaves its sequence unread; a later valid answer of the same sequence opens once', async () => {
    for (const wrong of [{ command_seq: 999 }, { run_id: 'run_x' }]) {
      const clock = timers()
      const { load, calls } = deferredLoad()
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(6))
      calls[0].resolve(waiting({ end_seq: 6 }))
      await settle()
      expect(watch.pending.f.commandSeq).toBe(5)
      expect(watch.pending.f.seenSeq).toBe(6)
      watch.observe('f', idle(11))                                           // the final idle run: no larger seq follows
      calls[1].resolve(failed({ end_seq: 11, ...wrong }))
      await settle()
      expect(watch.state.resultOpen).toBe(false)                             // not taken
      expect(watch.pending.f.seenSeq).toBe(6)                                // #11 is still unread
      expect(clock.live()).toHaveLength(1)                                   // a bounded re-read of #11
      watch.observe('f', idle(11))                                           // the same run again: the re-read reads it
      expect(calls).toHaveLength(2)
      await clock.runNext()
      expect(calls).toHaveLength(3)
      expect(calls[2].args).toEqual(['run_1', 5])
      calls[2].resolve(failed({ end_seq: 11 }))
      await settle()
      expect(watch.state.result?.state).toBe('failed')
      expect(watch.state.result?.commandSeq).toBe(5)
      expect(watch.state.seq).toBe(1)
      expect(Object.keys(watch.pending)).toEqual([])
    }
  })

  it('answers not taken are re-read a bounded number of times; then the same sequence is read on a recheck', async () => {
    const clock = timers()
    let answer = result({ command_seq: 999, end_seq: 11 })
    const load = vi.fn(async (..._args: unknown[]) => answer)
    const watch = createRunResultWatch({ load, schedule: clock.schedule, retry: { limit: 2, delayMs: () => 10 } })
    watch.restore([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }], [])
    watch.observe('f', idle(11))
    await settle()
    while (clock.live().length > 0) await clock.runNext()
    expect(load).toHaveBeenCalledTimes(3)                                    // first read + limit re-reads
    expect(watch.pending.f.stalled).toBe(true)
    expect(watch.pending.f.seenSeq).toBe(-1)
    watch.observe('f', idle(11))                                             // stalled: nothing by itself
    await settle()
    expect(load).toHaveBeenCalledTimes(3)
    answer = result({ end_seq: 11 })
    watch.recheck('f', idle(11))                                             // the run read again (resync)
    await settle()
    expect(load).toHaveBeenCalledTimes(4)
    expect(watch.state.result?.state).toBe('completed')
    expect(watch.state.seq).toBe(1)
  })

  it('another run (running or idle) seen while the command\'s run is read ends the watch; the late answer opens nothing', async () => {
    for (const other of [running(1, 'run_2'), idle(1, 'run_2')]) {
      const clock = timers()
      const { load, calls } = deferredLoad()
      const watch = createRunResultWatch({ load, schedule: clock.schedule })
      watch.arm('f', idle(4))
      watch.observe('f', idle(6))
      calls[0].resolve(waiting({ end_seq: 6 }))
      await settle()
      expect(watch.pending.f.commandRunId).toBe('run_1')
      watch.observe('f', idle(11))                                           // run_1's result is being read
      expect(calls).toHaveLength(2)
      watch.observe('f', other)                                              // ... and run_2 took the Flow
      expect(Object.keys(watch.pending)).toEqual([])                         // at once, read going on or not
      calls[1].resolve(failed({ end_seq: 11 }))                              // the old run_1 failure arrives late
      await settle()
      expect(watch.state.resultOpen).toBe(false)
      expect(watch.state.seq).toBe(0)
      expect(calls).toHaveLength(2)
      expect(clock.queue).toHaveLength(0)
    }
  })

  it('another run seen while a retry waits ends the watch and its timer', async () => {
    const clock = timers()
    const { load, calls } = deferredLoad()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.restore([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }], [])
    watch.observe('f', idle(11))
    calls[0].reject(httpError(502))
    await settle()
    expect(clock.live()).toHaveLength(1)
    watch.observe('f', running(1, 'run_2'))
    expect(clock.live()).toHaveLength(0)
    expect(Object.keys(watch.pending)).toEqual([])
    clock.queue[0].run()
    await settle()
    expect(calls).toHaveLength(1)
    expect(watch.state.resultOpen).toBe(false)
  })

  it('before the command is known, another run seen during the read is not taken for the old run\'s answer', async () => {
    const clock = timers()
    const { load, calls } = deferredLoad()
    const watch = createRunResultWatch({ load, schedule: clock.schedule })
    watch.arm('f', idle(4))
    watch.observe('f', idle(9))
    watch.observe('f', running(1, 'run_2'))
    calls[0].resolve(failed({ end_seq: 9 }))                                 // run_1's answer: run_2 came since
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(watch.pending.f.commandSeq).toBeNull()
    expect(clock.queue).toHaveLength(0)
    watch.observe('f', idle(3, 'run_2'))                                     // run_2's own read decides
    expect(calls[1].args).toEqual(['run_2'])
    calls[1].resolve(result({ run_id: 'run_2', command_seq: 1, end_seq: 3 }))
    await settle()
    expect(watch.state.result?.runId).toBe('run_2')
    expect(watch.state.seq).toBe(1)
  })
})
