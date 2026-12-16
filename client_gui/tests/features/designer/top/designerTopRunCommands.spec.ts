// The run buttons and the Run menu follow the run phase (idle / running / paused / stopping); rerun is never offered;
// every run command waits while one is answered; the band names status, command, idle reason and executions.
import { describe, expect, it } from 'vitest'
import { ALL_MENU_TARGETS, isMenuCommandEnabled, nextRunPhase, runBandView, runPhaseOf } from '@/features/designer/top/designerTop'

describe('designerTop run commands by phase', () => {
  const enabled = (phase: Parameters<typeof isMenuCommandEnabled>[1], busy = false) =>
    (['run.next', 'run.all', 'run.pause', 'run.resume', 'run.stop', 'run.rerun', 'run.validate'] as const).filter((cmd) =>
      isMenuCommandEnabled(cmd, phase, { ...ALL_MENU_TARGETS, runBusy: busy }),
    )

  it('each phase has its own commands; rerun is never offered', () => {
    expect(enabled('idle')).toEqual(['run.next', 'run.all', 'run.validate'])
    expect(enabled('running')).toEqual(['run.pause', 'run.stop'])
    expect(enabled('paused')).toEqual(['run.resume', 'run.stop'])
    expect(enabled('stopping')).toEqual([])
  })

  it('every run command waits while one is answered', () => {
    expect(enabled('idle', true)).toEqual([])
    expect(enabled('running', true)).toEqual([])
  })

  it('the phase is the server status; anything else is idle', () => {
    expect(runPhaseOf('running')).toBe('running')
    expect(runPhaseOf('stopping')).toBe('stopping')
    expect(runPhaseOf('idle')).toBe('idle')
    expect(runPhaseOf('completed')).toBe('idle')
    expect(runPhaseOf(null)).toBe('idle')
  })

  it('a source with no server run moves through the phases by the buttons alone', () => {
    expect(nextRunPhase('idle', 'run.next')).toBe('running')
    expect(nextRunPhase('running', 'run.pause')).toBe('paused')
    expect(nextRunPhase('paused', 'run.resume')).toBe('running')
    expect(nextRunPhase('running', 'run.stop')).toBe('idle')
    expect(nextRunPhase('running', 'run.next')).toBe('running')
  })

  it('the band names the command on a going run and the reason on an idle one', () => {
    expect(runBandView({ status: 'running', mode: 'step', runningExecutionCount: 2, requestedExecutionCount: 1, executionLimit: 4 }))
      .toMatchObject({ phase: 'running', command: 'step', idleReason: null, running: 2, requested: 1, limit: 4 })
    expect(runBandView({ status: 'idle', mode: 'full', idleReason: 'waiting_approval', pendingPropagationCount: 2, pendingNodeKeys: ['a', 'b'] }))
      .toMatchObject({ phase: 'idle', command: null, idleReason: 'waiting_approval', pendingCount: 2, pendingNodeKeys: ['a', 'b'] })
    expect(runBandView(null)).toBeNull()
  })
})
