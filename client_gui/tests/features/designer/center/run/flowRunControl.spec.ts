import { describe, expect, it, vi } from 'vitest'
import { computed, reactive } from 'vue'
import { refusal, runControl } from '@testkit/seed/features/designer/center/runControlFixture'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { fixtureFlowGraphSource } from '@/features/designer/center/graph/fixtureFlowGraphSource'
import { createFlowRunControl, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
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

// The top band's run buttons on the server Graph run: Run all starts or resumes the run, Next step runs one step
// (start or resume, then stop at once), Stop stops it. The draft is confirmed first; a refusal is kept with its server
// code and the run is read again; every answer reads the Canvas again. A Stop pressed while a start or resume is
// answered is kept and sent once the run is known. The Center session reads the run with every Graph read.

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
    startRun: async (_p, flowId) => {
      source.calls.push(`start ${flowId}`)
      await source.holds.start
      if (source.refuseStart) throw Object.assign(new Error('refused'), { code: source.refuseStart })
      seq += 1
      source.run = { runId: `run_${seq}`, status: 'running', openNodeKeys: ['gn_a'] }
      return source.run
    },
    stopRun: async (_p, runId) => {
      source.calls.push(`stop ${runId}`)
      source.run = { ...source.run!, status: 'stopped' }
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
  const runs = reactive<Record<string, FlowRunState>>({})
  const refresh = vi.fn()
  let open = true
  const ctl = createFlowRunControl({ source, projectId: () => P, isOpen: () => open, prepare, refresh }, runs)
  return { ctl, runs, refresh, close: () => (open = false) }
}

describe('flowRunControl run buttons', () => {
  it('runs all and keeps it going, stops, then resumes the same run with all', async () => {
    const source = fakeSource()
    const { ctl, runs, refresh } = control(source)
    expect(ctl.available).toBe(true)

    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`])
    expect(runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'running' }, mode: 'all', action: null, error: null })
    expect(refresh).toHaveBeenCalledWith(F)

    expect(await ctl.stop(F)).toBe(true)
    expect(source.calls.slice(2)).toEqual(['stop run_1'])
    expect(runs[F]).toMatchObject({ run: { status: 'stopped' }, mode: null })

    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls.slice(3)).toEqual([`current ${F}`, 'resume run_1'])
    expect(runs[F].run?.status).toBe('running')
  })

  it('runs one step by starting then stopping at once; on a running run it only stops', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`, 'stop run_1'])
    expect(runs[F]).toMatchObject({ run: { status: 'stopped' }, mode: null })

    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls.slice(3)).toEqual([`current ${F}`, 'resume run_1', 'stop run_1'])

    source.run = { runId: 'run_9', status: 'running', openNodeKeys: [] }
    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls.slice(6)).toEqual([`current ${F}`, 'stop run_9'])
  })

  it('keeps the pending action while the start is answered and takes no second command meanwhile', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    const going = ctl.run(F, 'all')
    expect(runs[F].action).toBe('all')
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(await ctl.run(F, 'all')).toBe(false)
    expect(await going).toBe(true)
    expect(runs[F]).toMatchObject({ action: null, run: { status: 'running' }, mode: 'all' })
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`])
  })

  // The Shell shows the waiting button as ■ Stop (enabled): its click must not be lost.
  it('keeps a stop pressed while the start is answered and stops the run once the start names it', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    const release = hold(source, 'start')
    const going = ctl.run(F, 'all')
    await settle(2)
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`])
    expect(runs[F].action).toBe('all')

    const stopping = ctl.stop(F)
    await settle(2)
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`])
    release()
    expect(await going).toBe(true)
    expect(await stopping).toBe(true)
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`, 'stop run_1'])
    expect(source.run?.status).toBe('stopped')
    expect(runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'stopped' }, action: null, mode: null, error: null })

    // The kept stop went with that action: the next all resumes and keeps going.
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls.slice(3)).toEqual([`current ${F}`, 'resume run_1'])
    expect(runs[F]).toMatchObject({ run: { status: 'running' }, mode: 'all' })
  })

  it('stops the resumed run when a stop is pressed while the resume is answered (all and next)', async () => {
    const source = fakeSource({ runId: 'run_4', status: 'stopped', openNodeKeys: [] })
    const { ctl, runs } = control(source)
    let release = hold(source, 'resume')
    let going = ctl.run(F, 'all')
    await settle(2)
    let stopping = ctl.stop(F)
    release()
    expect(await going).toBe(true)
    expect(await stopping).toBe(true)
    expect(source.calls).toEqual([`current ${F}`, 'resume run_4', 'stop run_4'])
    expect(runs[F]).toMatchObject({ run: { status: 'stopped' }, mode: null })

    release = hold(source, 'resume')
    going = ctl.run(F, 'next')
    await settle(2)
    stopping = ctl.stop(F)
    release()
    expect(await going).toBe(true)
    expect(await stopping).toBe(true)
    expect(source.calls.slice(3)).toEqual([`current ${F}`, 'resume run_4', 'stop run_4'])
    expect(runs[F].run?.status).toBe('stopped')
  })

  it('starts nothing when a stop went first; a refused start keeps its refusal', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    const release = hold(source, 'current')
    const going = ctl.run(F, 'all')
    await settle(2)
    const stopping = ctl.stop(F)
    release()
    expect(await going).toBe(false)
    expect(await stopping).toBe(true)
    await settle(2)
    expect(source.calls.filter((call) => !call.startsWith('current'))).toEqual([])
    expect(runs[F]).toMatchObject({ run: null, action: null, mode: null, error: null })

    // A start refused while a stop waited: nothing ran, the refusal is told, and the stop did not stop anything.
    source.refuseStart = 'run_policy_undecided'
    const refused = hold(source, 'start')
    const failing = ctl.run(F, 'all')
    await settle(2)
    const stopped = ctl.stop(F)
    refused()
    expect(await failing).toBe(false)
    expect(await stopped).toBe(false)
    expect(runs[F].error?.code).toBe('run_policy_undecided')
    expect(source.calls.filter((call) => call.startsWith('stop'))).toEqual([])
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
    expect(source.calls).toEqual([`current ${F}`, `start ${F}`, `current ${F}`])
    expect(await ctl.run(F, 'all')).toBe(false)
    expect(runs[F].error?.seq).toBe(2)
    source.refuseStart = null
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(runs[F].error).toBeNull()
  })

  it('keeps the server run on read; drops answers of a closed tab; forget and clear drop the state', async () => {
    const source = fakeSource({ runId: 'run_7', status: 'stopped', openNodeKeys: [] })
    const { ctl, runs, close } = control(source)
    ctl.read(F)
    await settle(2)
    expect(runs[F].run).toMatchObject({ runId: 'run_7', status: 'stopped' })
    ctl.forget(F)
    expect(runs[F]).toBeUndefined()

    close()
    ctl.read(F)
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
    const source = fakeSource({ runId: 'run_3', status: 'stopped', openNodeKeys: [] })
    const center = createDesignerCenterSession({ source })
    center.setProject(P)
    expect(center.canRun).toBe(true)
    center.openFlow({ projectId: P, flowId: F, flowName: 'Canvas' })
    await settle(2)
    expect(center.activeRun.value?.run).toMatchObject({ runId: 'run_3', status: 'stopped' })
    // What the Shell shows is derived (computed): every change of the run state must reach it.
    const shown = computed(() => `${center.activeRun.value?.action ?? '-'} ${center.activeRun.value?.run?.status ?? '-'}`)
    expect(shown.value).toBe('- stopped')

    const going = center.runFlow(F, 'all')
    expect(shown.value).toBe('all stopped')
    expect(await going).toBe(true)
    expect(shown.value).toBe('- running')
    expect(center.activeRun.value).toMatchObject({ run: { status: 'running' }, mode: 'all' })
    expect(await center.stopRun(F)).toBe(true)
    expect(shown.value).toBe('- stopped')

    center.closeFlow(F)
    expect(center.activeRun.value).toBeNull()
    expect(center.state.runs[F]).toBeUndefined()
    center.dispose()
  })
})
