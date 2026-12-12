import { afterEach, describe, expect, it } from 'vitest'
import type { FlowGitExecution } from '@/features/project'
import {
  clearGitTabResult,
  gitTabActivity,
  observeGitTabActivity,
  pruneGitTabActivity,
  setActiveGitTab,
  setGitTabActivity,
} from '@/features/designer/center/gitTabActivity'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The server Git runs shown on the Flow tabs: polling of the running runs, the marks they leave, and the stop with the Center.

const STEPS: FlowGitExecution['steps'] = ['commit', 'update', 'merge', 'push']
const run = (over: Partial<FlowGitExecution> = {}): FlowGitExecution =>
  ({ jobId: 'job-1', status: 'running', steps: STEPS, cursor: 2, error: null, skipped: {}, ...over })

// A stand-in for the Project's run reads; `reads` records the Flow of each read, oldest first.
function sourceOf(answer: (flowId: string) => FlowGitExecution | null | Promise<FlowGitExecution | null>) {
  const reads: string[] = []
  return {
    reads,
    loadRun: async (flowId: string) => {
      reads.push(flowId)
      return answer(flowId)
    },
  }
}

afterEach(() => {
  pruneGitTabActivity(new Set())
})

describe('server Git runs in the Flow tabs', () => {
  it('reads every open tab once, polls only running runs, and stops with the Center', async () => {
    const clock = fakeClock()
    let done = false
    const source = sourceOf((id) => (id === 'A' ? run(done ? { status: 'complete', cursor: 4 } : {}) : run({ jobId: 'job-b', status: 'complete', cursor: 4 })))
    const stop = observeGitTabActivity(() => ['A', 'B'], source, 3000)
    await settle(2)
    expect(gitTabActivity.A).toEqual({ state: 'running', step: 'merge', code: null })
    // B had ended before the screen first read it: an old result, no mark.
    expect(gitTabActivity.B).toBeUndefined()
    done = true
    await clock.advance(3100)
    expect(gitTabActivity.A.state).toBe('done')
    // B ended before it was first read: it is never read again.
    expect(source.reads.filter((id) => id === 'B')).toHaveLength(1)
    stop()
    const reads = source.reads.length
    await clock.advance(9000)
    expect(source.reads).toHaveLength(reads)
  })

  it.each([
    ['complete', run({ status: 'complete', cursor: 4 })],
    ['stopped', run({ status: 'stopped', cursor: 3, error: 'push_rejected' })],
    ['remaining', run({ status: 'remaining', cursor: 4 })],
    ['skipped update', run({ status: 'complete', cursor: 4, skipped: { update: 'git_busy' } })],
  ] as const)('does not light a tab for an old %s run when it opens', async (_name, old) => {
    const source = sourceOf(() => old)
    const stop = observeGitTabActivity(() => ['A', 'B'], source, 3000)
    await settle(2)
    expect(gitTabActivity).toEqual({})
    stop()
  })

  it('does not bring back a result the tab cleared', async () => {
    const clock = fakeClock()
    let stopped = false
    const source = sourceOf(() => (stopped ? run({ status: 'stopped', cursor: 3, error: 'push_rejected' }) : run()))
    const stop = observeGitTabActivity(() => ['A'], source, 3000)
    await settle(2)
    stopped = true
    await clock.advance(3100)
    expect(gitTabActivity.A).toEqual({ state: 'failed', step: 'push', code: 'push_rejected' })
    clearGitTabResult('A')
    await clock.advance(9000)
    expect(gitTabActivity.A).toBeUndefined()
    stop()
  })

  it('shows work left after a run as remaining, the way the run box does', async () => {
    const clock = fakeClock()
    let ended = false
    const source = sourceOf(() => run(ended ? { status: 'remaining', cursor: 4 } : {}))
    const stop = observeGitTabActivity(() => ['A'], source, 3000)
    await settle(2)
    ended = true
    await clock.advance(3100)
    expect(gitTabActivity.A).toEqual({ state: 'remaining', step: null, code: null })
    stop()
  })

  it('drops the shown tab\'s result the moment its run ends, and keeps it on another tab', async () => {
    const clock = fakeClock()
    let ended = false
    const source = sourceOf(() => run(ended ? { status: 'complete', cursor: 4 } : {}))
    setActiveGitTab('A')
    const stop = observeGitTabActivity(() => ['A', 'B'], source, 3000)
    await settle(2)
    expect(gitTabActivity.A?.state).toBe('running')
    expect(gitTabActivity.B?.state).toBe('running')
    ended = true
    await clock.advance(3100)
    expect(gitTabActivity.A).toBeUndefined()
    expect(gitTabActivity.B).toEqual({ state: 'done', step: null, code: null })
    setActiveGitTab('B')
    expect(gitTabActivity.B).toBeUndefined()
    stop()
  })

  it('leaves a run the panel reports to the panel, and reads it again once the panel lets go', async () => {
    const clock = fakeClock()
    const source = sourceOf(() => run())
    setGitTabActivity('A', { state: 'running', step: 'commit', code: null })
    const stop = observeGitTabActivity(() => ['A'], source, 3000)
    await settle(2)
    await clock.advance(9000)
    // The first read only; the panel's own poll follows the run.
    expect(source.reads).toHaveLength(1)
    expect(gitTabActivity.A).toEqual({ state: 'running', step: 'commit', code: null })
    // Another Flow shown: the panel drops its mark, the run goes on in the server.
    setGitTabActivity('A', null)
    await clock.advance(3100)
    expect(gitTabActivity.A).toEqual({ state: 'running', step: 'merge', code: null })
    stop()
  })

  it('shows the result of a run the panel let go of even if it ended meanwhile', async () => {
    const clock = fakeClock()
    const source = sourceOf(() => run({ status: 'complete', cursor: 4 }))
    setGitTabActivity('A', { state: 'running', step: 'push', code: null })
    const stop = observeGitTabActivity(() => ['A'], source, 3000)
    await settle(2)
    setGitTabActivity('A', null)
    await clock.advance(3100)
    expect(gitTabActivity.A).toEqual({ state: 'done', step: null, code: null })
    stop()
  })

  it('ignores a late answer for a closed tab', async () => {
    let resolve!: (value: FlowGitExecution | null) => void
    const source = sourceOf(() => new Promise<FlowGitExecution | null>((r) => { resolve = r }))
    let tabs = ['A']
    const stop = observeGitTabActivity(() => tabs, source, 3000)
    tabs = []
    resolve(run())
    await settle(2)
    expect(gitTabActivity.A).toBeUndefined()
    stop()
  })
})
