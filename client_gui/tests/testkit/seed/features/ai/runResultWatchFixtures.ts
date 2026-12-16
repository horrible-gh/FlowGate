// Command results, run states, a load and a retry timer that the run result watch tests drive by hand.
import { vi } from 'vitest'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import { settle } from '@testkit/time/settle'

export function raw(over: Record<string, unknown> = {}) {
  return {
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', started_at: '2026-11-07T00:00:00.000+00:00',
    ended_at: '2026-11-07T00:00:01.000+00:00', ended: true, end_seq: 9, state: 'completed', idle_reason: 'completed',
    next_state: 'completed', counts: { done: 1, failed: 0, waiting: 0 }, nodes: [], failure: null, failures: [],
    roles: { instruction: [], execution: [], review: [] }, message_count: 0, messages: [],
    ...over,
  }
}
export const result = (over: Record<string, unknown> = {}) => toFlowCommandResult(raw(over))
export const failed = (over: Record<string, unknown> = {}) => result({ state: 'failed', idle_reason: 'needs_intervention',
  failure: { node_key: 'gn_1', title: 'c', code: 'call_failed', detail: 'exit_nonzero' }, ...over })
export const waiting = (over: Record<string, unknown> = {}) => result({ state: 'waiting', continues: true,
  idle_reason: 'needs_intervention', next_state: 'needs_intervention', ...over })
export const idle = (seq: number, runId = 'run_1') => ({ runId, status: 'idle', lastEventSeq: seq })
export const running = (seq: number, runId = 'run_1') => ({ runId, status: 'running', lastEventSeq: seq })

/** A load whose answers the test settles one by one (in the order they were asked). */
export function deferredLoad() {
  const calls: { args: unknown[]; resolve: (r: unknown) => void; reject: (e: unknown) => void }[] = []
  const load = vi.fn((...args: unknown[]) => new Promise<any>((resolve, reject) => calls.push({ args, resolve, reject })))
  return { load, calls }
}

/** A stand-in timer: the retries wait until the test runs them. */
export function timers() {
  const queue: { run: () => void; ms: number; cancelled: boolean }[] = []
  const schedule = vi.fn((run: () => void, ms: number) => {
    const entry = { run, ms, cancelled: false }
    queue.push(entry)
    return () => { entry.cancelled = true }
  })
  const live = () => queue.filter((e) => !e.cancelled)
  const runNext = async () => {
    const entry = live()[0]
    entry.cancelled = true
    entry.run()
    await settle()
  }
  return { schedule, queue, live, runNext }
}

/** A timer whose cancel comes too late: the callback still runs (a retry firing just as the run went on). */
export function lateTimers() {
  const queue: (() => void)[] = []
  const schedule = vi.fn((run: () => void) => {
    queue.push(run)
    return () => {}
  })
  return { schedule, queue }
}

export const networkError = () => Object.assign(new Error('Network Error'), { network: true })
export const httpError = (status: number) => Object.assign(new Error(`HTTP ${status}`), { status })
