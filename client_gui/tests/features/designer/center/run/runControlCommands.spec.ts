// The run commands on the run control: Next step / Run all are one step / full command (no stop after it, the draft
// confirmed on an idle Flow only); Pause / Resume / Stop are one call each; a refusal keeps the server's code and message.
// A run status not confirmed yet (being read, read failed) is not treated as idle, and the run commands wait for it.
import { describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import { settle } from '@testkit/time/settle'
import type { FlowGraphSource, FlowRunCommand, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { fixtureFlowGraphSource } from '@/features/designer/center/graph/fixtureFlowGraphSource'
import { createFlowRunControl, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { ALL_MENU_TARGETS, isMenuCommandEnabled } from '@/features/designer/top/designerTop'

const P = 'p'
const F = 'p.ui.0001'

interface FakeRunSource extends FlowGraphSource {
  calls: string[]
  run: FlowRunInfo | null
  refuse: { code: string; message: string } | null
}

function fakeSource(initial: FlowRunInfo | null = null): FakeRunSource {
  const source: FakeRunSource = {
    ...fixtureFlowGraphSource,
    calls: [],
    run: initial,
    refuse: null,
    loadRun: async (_p, flowId) => {
      source.calls.push(`current ${flowId}`)
      return source.run
    },
    startRun: async (_p, flowId, mode?: FlowRunCommand) => {
      source.calls.push(`command ${flowId} ${mode}`)
      if (source.refuse) throw Object.assign(new Error(source.refuse.message), { code: source.refuse.code })
      source.run = { runId: 'run_1', status: 'running', openNodeKeys: ['gn_a'], mode: mode ?? 'full' }
      return source.run
    },
    pauseRun: async (_p, runId) => {
      source.calls.push(`pause ${runId}`)
      source.run = { ...source.run!, status: 'paused' }
      return source.run
    },
    resumeRun: async (_p, runId) => {
      source.calls.push(`resume ${runId}`)
      source.run = { ...source.run!, status: 'running' }
      return source.run
    },
    stopRun: async (_p, runId) => {
      source.calls.push(`stop ${runId}`)
      source.run = { ...source.run!, status: 'stopping' }
      return source.run
    },
  }
  return source
}

function control(source: FakeRunSource, prepare: () => boolean = () => true) {
  const runs = reactive<Record<string, FlowRunState>>({})
  const prepared: string[] = []
  const refreshed: string[] = []
  const ctl = createFlowRunControl({
    source,
    projectId: () => P,
    isOpen: () => true,
    prepare: (flowId) => {
      prepared.push(flowId)
      return prepare()
    },
    refresh: (flowId) => refreshed.push(flowId),
  }, runs)
  return { ctl, runs, prepared, refreshed }
}

describe('flowRunControl one server call per button', () => {
  it('the next step is one step command and nothing is stopped after it', async () => {
    const source = fakeSource()
    const { ctl, runs, prepared, refreshed } = control(source)
    expect(await ctl.run(F, 'next')).toBe(true)
    expect(source.calls).toEqual([`command ${F} step`])
    expect(prepared).toEqual([F])
    expect(runs[F].run?.status).toBe('running')
    expect(refreshed).toEqual([F])
  })

  it('the run all is one full command', async () => {
    const source = fakeSource({ runId: 'run_1', status: 'idle', openNodeKeys: [], idleReason: 'completed' })
    const { ctl } = control(source)
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(source.calls).toEqual([`command ${F} full`])
  })

  it('a locked run takes no command and its draft is not confirmed', async () => {
    const source = fakeSource({ runId: 'run_1', status: 'paused', openNodeKeys: [] })
    const { ctl, runs, prepared } = control(source)
    ctl.read(F)
    await settle(2)
    expect(runs[F].run?.status).toBe('paused')
    source.calls.length = 0
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(prepared).toEqual([])
    expect(source.calls.some((call) => call.startsWith('command'))).toBe(false)
  })

  it('a refused draft confirmation sends no command', async () => {
    const source = fakeSource()
    const { ctl } = control(source, () => false)
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(source.calls.some((call) => call.startsWith('command'))).toBe(false)
  })

  it('pause, resume and stop are one call each on the known run', async () => {
    const source = fakeSource()
    const { ctl, runs } = control(source)
    await ctl.run(F, 'all')
    source.calls.length = 0
    expect(await ctl.pause(F)).toBe(true)
    expect(runs[F].run?.status).toBe('paused')
    expect(await ctl.resume(F)).toBe(true)
    expect(runs[F].run?.status).toBe('running')
    expect(await ctl.stop(F)).toBe(true)
    expect(runs[F].run?.status).toBe('stopping')
    expect(source.calls.filter((call) => !call.startsWith('current'))).toEqual(['pause run_1', 'resume run_1', 'stop run_1'])
  })

  it('a refusal keeps the server code without copying response text', async () => {
    const source = fakeSource()
    source.refuse = { code: 'graph_run_locked', message: 'A running, paused or stopping flow cannot be edited.' }
    const { ctl, runs } = control(source)
    expect(await ctl.run(F, 'next')).toBe(false)
    expect(runs[F].error?.code).toBe('graph_run_locked')
    expect(runs[F].error?.message).toBe('')
    expect(runs[F].error?.stage).toBe('start')
  })
})

describe('flowRunControl whether the run status is confirmed', () => {
  it('a Flow is unread, then reading, then read', async () => {
    const source = fakeSource({ runId: 'run_1', status: 'running', openNodeKeys: [] })
    const { ctl, runs } = control(source)
    ctl.read(F)
    expect(runs[F].readState).toBe('reading')
    await settle(2)
    expect(runs[F]).toMatchObject({ readState: 'read', run: { status: 'running' } })
  })

  it('a failed read keeps the run last read but no longer confirms it', async () => {
    const source = fakeSource({ runId: 'run_1', status: 'running', openNodeKeys: [] })
    const { ctl, runs } = control(source)
    ctl.read(F)
    await settle(2)
    source.loadRun = async () => {
      throw new Error('offline')
    }
    ctl.read(F)
    await settle(2)
    expect(runs[F]).toMatchObject({ readState: 'failed', run: { status: 'running' } })
  })

  it('a command answer confirms the run', async () => {
    const { ctl, runs } = control(fakeSource())
    await ctl.run(F, 'all')
    expect(runs[F]).toMatchObject({ readState: 'read', run: { status: 'running' } })
  })

  it('every run command waits while the run status is not confirmed', () => {
    for (const phase of ['idle', 'running', 'paused'] as const) {
      const shown = (['run.next', 'run.all', 'run.pause', 'run.resume', 'run.stop', 'run.validate'] as const).filter((cmd) =>
        isMenuCommandEnabled(cmd, phase, { ...ALL_MENU_TARGETS, runUnknown: true }),
      )
      expect(shown).toEqual([])
    }
  })
})
