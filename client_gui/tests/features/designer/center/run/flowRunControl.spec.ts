import { describe, expect, it, vi } from 'vitest'
import { computed, reactive } from 'vue'
import { refusal, runControl } from '@testkit/seed/features/designer/center/runControlFixture'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { fixtureFlowGraphSource } from '@/features/designer/center/graph/fixtureFlowGraphSource'
import { createFlowRunControl, createFlowRunState, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { settle } from '@testkit/time/settle'

describe('pre-confirm adoption assessment', () => {
  it.each(['all', 'next'] as const)('refuses %s before confirmation or start', async (mode) => {
    const { ctl, trail, runs } = runControl({ check: async () => refusal() })
    expect(await ctl.run('f', mode)).toBe(false)
    expect(trail).not.toContain('prepare')
    expect(trail).not.toContain('start')
    expect(runs.f.error).toMatchObject({ kind: 'run', code: 'run_policy_undecided', status: 409, message: '', action: 'start', mode, stage: 'revision', outcome: 'rejected' })
    ctl.clear()
  })

  it('saves, assesses, confirms and then starts when allowed', async () => {
    const { ctl, trail } = runControl()
    expect(await ctl.run('f', 'all')).toBe(true)
    expect(trail.indexOf('save')).toBeLessThan(trail.indexOf('check'))
    expect(trail.indexOf('check')).toBeLessThan(trail.indexOf('prepare'))
    expect(trail.indexOf('prepare')).toBeLessThan(trail.indexOf('start'))
    ctl.clear()
  })

  it('retains the existing confirm/start flow when the assessment request fails', async () => {
    const { ctl, trail } = runControl({ check: async () => { throw new Error('offline') } })
    expect(await ctl.run('f', 'all')).toBe(true)
    expect(trail.filter((x) => x === 'prepare')).toHaveLength(1)
    expect(trail.filter((x) => x === 'start')).toHaveLength(1)
    ctl.clear()
  })

  it.each(['running', 'stopping', 'paused', null])('does not assess a %s run', async (status) => {
    const { ctl, trail } = runControl({ status })
    expect(await ctl.run('f', 'all')).toBe(status === null)
    expect(trail).not.toContain('check')
    expect(trail.filter((x) => x === 'prepare')).toHaveLength(status === null ? 1 : 0)
    ctl.clear()
  })

  it('assesses a confirmed latest candidate even when no draft will be confirmed', async () => {
    const { ctl, trail } = runControl({ status: 'idle', draft: false })
    expect(await ctl.run('f', 'next')).toBe(true)
    expect(trail.filter((x) => x === 'check')).toHaveLength(1)
    expect(trail).not.toContain('save')
    ctl.clear()
  })

  it('never assesses or confirms an unsaved candidate', async () => {
    const { ctl, trail } = runControl({ saved: false })
    expect(await ctl.run('f', 'all')).toBe(false)
    expect(trail).not.toContain('check')
    expect(trail).not.toContain('prepare')
    ctl.clear()
  })
})

describe('confirmed latest candidate', () => {
  it('refuses before start without creating or confirming a draft', async () => {
    const { ctl, trail } = runControl({ status: 'idle', draft: false, check: async () => refusal() })
    expect(await ctl.run('f', 'next')).toBe(false)
    expect(trail).not.toContain('prepare')
    expect(trail).not.toContain('save')
    expect(trail).not.toContain('start')
    ctl.clear()
  })
})

// The top band sends one command per button: full / step start, pause, resume, or stop.
// A single pending action prevents other commands until the server answers.
// The server owns the run identity, status, and step completion.
const P = 'p'
const F = 'p.ui.0001'

type Request = 'current' | 'start' | 'resume'

interface FakeRunSource extends FlowGraphSource {
  calls: string[]
  run: FlowRunInfo | null
  refuseStart: string | null
  /** A request named here is sent (recorded) but answered only once the promise settles. */
  holds: Partial<Record<Request, Promise<void>>>
}

function fakeSource(initial: FlowRunInfo | null = null): FakeRunSource {
  let seq = 0
  const source: FakeRunSource = {
    ...fixtureFlowGraphSource,
    calls: [],
    run: initial,
    refuseStart: null,
    holds: {},
    loadRun: async (_p, flowId) => {
      source.calls.push(`current ${flowId}`)
      await source.holds.current
      return source.run
    },
    startRun: async (_p, flowId, mode) => {
      source.calls.push(`start ${flowId} ${mode}`)
      await source.holds.start
      if (source.refuseStart) throw Object.assign(new Error('refused'), { code: source.refuseStart, status: 409 })
      const runId = source.run?.runId ?? `run_${++seq}`
      source.run = { runId, status: mode === 'step' ? 'idle' : 'running', openNodeKeys: ['gn_a'] }
      return source.run
    },
    stopRun: async (_p, runId) => {
      source.calls.push(`stop ${runId}`)
      source.run = { ...source.run!, status: 'idle' }
      return source.run
    },
    pauseRun: async (_p, runId) => {
      source.calls.push(`pause ${runId}`)
      source.run = { ...source.run!, status: 'paused' }
      return source.run
    },
    resumeRun: async (_p, runId) => {
      source.calls.push(`resume ${runId}`)
      await source.holds.resume
      source.run = { ...source.run!, status: 'running' }
      return source.run
    },
  }
  return source
}

/** Holds the answer to the next such request until the returned release is called. */
function hold(source: FakeRunSource, request: Request): () => void {
  let release!: () => void
  source.holds[request] = new Promise<void>((resolve) => (release = resolve))
  return () => {
    delete source.holds[request]
    release()
  }
}

function control(source: FakeRunSource, prepare: () => boolean | Promise<boolean> = () => true) {
  const runs = reactive<Record<string, FlowRunState>>({
    [F]: { ...createFlowRunState(), run: source.run, readState: 'read' },
  })
  const refresh = vi.fn()
  let open = true
  const ctl = createFlowRunControl({ source, projectId: () => P, isOpen: () => open, prepare, refresh }, runs)
  return { ctl, runs, refresh, close: () => (open = false) }
}

describe('flowRunControl run buttons', () => {
  it('runs all, stops, then starts a full command on the same idle run', async () => {
    const source = fakeSource()
    const { ctl, runs, refresh } = control(source)
    expect(ctl.available).toBe(true)
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls).toEqual([`start ${F} full`])
    expect(runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'running' }, action: null, error: null })
    expect(refresh).toHaveBeenCalledWith(F)

    expect(await ctl.stop(F)).toBe(true)
    expect(source.calls).toEqual([`start ${F} full`, 'stop run_1'])
    expect(runs[F]).toMatchObject({ run: { status: 'idle' }, action: null })

    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls.slice(2)).toEqual([`start ${F} full`])
    expect(runs[F].run).toMatchObject({ runId: 'run_1', status: 'running' })
  })

  it('sends one step command and uses the server settled status without sending stop or resume', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls).toEqual([`start ${F} step`])
    expect(runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'idle' }, action: null })

    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls).toEqual([`start ${F} step`, `start ${F} step`])
    source.run = { runId: 'run_9', status: 'running', openNodeKeys: [] }
    ctl.read(F)
    await settle()
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(source.calls.every(call => !call.startsWith('stop'))).toBe(true)
    expect(runs[F].run).toMatchObject({ runId: 'run_9', status: 'running' })
  })

  it('keeps the pending action while the start is answered and takes no second command meanwhile', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    const release = hold(source, 'start')
    const going = ctl.run(F, 'all')
    await settle()
    expect(runs[F].action).toBe('all')
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(await ctl.run(F, 'all')).toBe(false)
    release()
    expect(await going).toBe(true)
    expect(runs[F]).toMatchObject({ action: null, run: { status: 'running' } })
    expect(source.calls).toEqual([`start ${F} full`])
  })

  it('does not queue stop while start is pending and stops once the server names the run', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    const release = hold(source, 'start')
    const going = ctl.run(F, 'all')
    await settle()
    expect(source.calls).toEqual([`start ${F} full`])
    expect(runs[F].action).toBe('all')
    expect(await ctl.stop(F)).toBe(false)
    release()
    expect(await going).toBe(true)
    expect(source.calls).toEqual([`start ${F} full`])
    expect(await ctl.stop(F)).toBe(true)
    expect(source.calls).toEqual([`start ${F} full`, 'stop run_1'])
    expect(runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'idle' }, action: null, error: null })
  })

  it('pauses, resumes and stops the known run without starting another command', async () => {
    const source = fakeSource({ runId: 'run_4', status: 'running', openNodeKeys: [] })
    const { ctl, runs } = control(source)
    expect(await ctl.pause(F)).toBe(true)
    expect(runs[F].run?.status).toBe('paused')
    const release = hold(source, 'resume')
    const going = ctl.resume(F)
    await settle()
    expect(await ctl.stop(F)).toBe(false)
    expect(await ctl.run(F, 'next')).toBe(false)
    release()
    expect(await going).toBe(true)
    expect(runs[F].run?.status).toBe('running')
    expect(await ctl.stop(F)).toBe(true)
    expect(source.calls).toEqual(['pause run_4', 'resume run_4', 'stop run_4'])
    expect(runs[F].run?.status).toBe('idle')
  })

  it('drops a pending action when its tab closes and keeps a later refused start on a new tab', async () => {
    const source = fakeSource()
    const first = control(source)
    const release = hold(source, 'start')
    const going = first.ctl.run(F, 'all')
    await settle()
    first.close()
    first.ctl.forget(F)
    release()
    expect(await going).toBe(false)
    expect(first.runs[F]).toBeUndefined()

    // A server refusal while another stop is attempted: only the refusal is recorded.
    source.run = null
    source.refuseStart = 'run_policy_undecided'
    const { ctl, runs } = control(source)
    const refused = hold(source, 'start')
    const failing = ctl.run(F, 'all')
    await settle()
    expect(await ctl.stop(F)).toBe(false)
    refused()
    expect(await failing).toBe(false)
    expect(runs[F].error).toMatchObject({ code: 'run_policy_undecided', outcome: 'rejected' })
    expect(source.calls.filter(call => call.startsWith('stop'))).toEqual([])
  })

  it('starts nothing when the draft could not be confirmed', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source, async () => false)
    expect(await ctl.run(F, 'all')).toBe(false)
    expect(source.calls.filter((call) => !call.startsWith('current'))).toEqual([])
    expect(runs[F].run).toBeNull()
  })

  it('keeps the refusal code with a new seq each time and reads the run again', async () => {
    const source = fakeSource()
    source.refuseStart = 'run_policy_undecided'
    const { ctl, runs } = control(source)
    expect(await ctl.run(F, 'all')).toBe(false)
    await settle(2)
    expect(runs[F].error).toMatchObject({ code: 'run_policy_undecided', seq: 1 })
    expect(source.calls).toEqual([`start ${F} full`, `current ${F}`])
    expect(await ctl.run(F, 'all')).toBe(false)
    expect(runs[F].error?.seq).toBe(2)
    source.refuseStart = null
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(runs[F].error).toBeNull()
  })

  it('keeps the server run on read; drops answers of a closed tab; forget and clear drop the state', async () => {
    const source = fakeSource({ runId: 'run_7', status: 'idle', openNodeKeys: [] })
    const { ctl, runs, close } = control(source)
    ctl.read(F)
    await settle(2)
    expect(runs[F].run).toMatchObject({ runId: 'run_7', status: 'idle' })
    const release = hold(source, 'current')
    ctl.read(F)
    close()
    ctl.forget(F)
    expect(runs[F]).toBeUndefined()
    release()
    await settle(2)
    expect(runs[F]).toBeUndefined()
    ctl.clear()
    expect(Object.keys(runs)).toEqual([])
  })

  it('offers no run from a source that runs nothing', async () => {
    const { ctl } = control({ ...fixtureFlowGraphSource } as FakeRunSource)
    expect(ctl.available).toBe(false)
    expect(await ctl.run(F, 'all')).toBe(false)
  })
})

describe('Center session run with the Graph', () => {
  it('reads the run with the Graph, runs and stops it, and forgets it with the tab', async () => {
    const source = fakeSource({ runId: 'run_3', status: 'idle', openNodeKeys: [] })
    const center = createDesignerCenterSession({ source })
    center.setProject(P)
    expect(center.canRun).toBe(true)
    center.openFlow({ projectId: P, flowId: F, flowName: 'Canvas' })
    await settle(2)
    expect(center.activeRun.value?.run).toMatchObject({ runId: 'run_3', status: 'idle' })
    // What the Shell shows is derived (computed): every change of the run state must reach it.
    const shown = computed(() => `${center.activeRun.value?.action ?? '-'} ${center.activeRun.value?.run?.status ?? '-'}`)
    expect(shown.value).toBe('- idle')

    const going = center.runFlow(F, 'all')
    expect(shown.value).toBe('all idle')
    expect(await going).toBe(true)
    expect(shown.value).toBe('- running')
    expect(center.activeRun.value).toMatchObject({ run: { status: 'running' }, action: null })
    // The command refreshes the Canvas and the run; the next button waits for that read.
    await settle()
    expect(center.activeRunStatus.value.known).toBe(true)
    expect(await center.stopRun(F)).toBe(true)
    expect(shown.value).toBe('- idle')

    center.closeFlow(F)
    expect(center.activeRun.value).toBeNull()
    expect(center.state.runs[F]).toBeUndefined()
    center.dispose()
  })
})
