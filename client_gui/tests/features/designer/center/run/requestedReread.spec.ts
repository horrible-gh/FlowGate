// The requested-reread timer re-reads the run while requests are pending, and stops once none are left or the run pauses.
import { describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { fakeClock } from '@testkit/time/fakeClock'
import { fixtureFlowGraphSource } from '@/features/designer/center/graph/fixtureFlowGraphSource'
import type { FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { createFlowRunControl, REQUESTED_REREAD_MS, type FlowRunState } from '@/features/designer/center/run/flowRunControl'

describe('requested reread timer', () => {
  it.each(['empty', 'paused'] as const)('rearms while requested and stops when %s', async (ending) => {
    const clock = fakeClock()
    let run: FlowRunInfo = { runId: 'run', status: 'running', openNodeKeys: [], requestedExecutionCount: 1 }
    const loadRun = vi.fn(async () => run)
    const source = { ...fixtureFlowGraphSource, loadRun, startRun: vi.fn(async () => run),
      resumeRun: vi.fn(async () => run), stopRun: vi.fn(async () => run) }
    const control = createFlowRunControl({ source, projectId: () => 'p', isOpen: () => true,
      prepare: () => true, refresh: vi.fn() }, reactive<Record<string, FlowRunState>>({}))
    await control.read('p.ui.reread')
    expect(loadRun).toHaveBeenCalledTimes(1)
    await clock.advance(REQUESTED_REREAD_MS)
    expect(loadRun).toHaveBeenCalledTimes(2)
    await clock.advance(REQUESTED_REREAD_MS)
    expect(loadRun).toHaveBeenCalledTimes(3)
    run = { ...run, ...(ending === 'empty' ? { requestedExecutionCount: 0 } : { status: 'paused' as const }) }
    await control.read('p.ui.reread')
    const count = loadRun.mock.calls.length
    await clock.advance(REQUESTED_REREAD_MS * 3)
    expect(loadRun).toHaveBeenCalledTimes(count)
  })
})
