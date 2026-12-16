import { effectScope, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useGateRecoveryRefresh } from '@/features/gate/useGateRecoveryRefresh'
import { GATE_RUN_EVENTS, gateRunEventMatches } from '@/features/designer/resources/useGateContext'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The recovery read interval of the hook. The source keeps it inline (no exported constant), so it is written once here.
const RECOVERY_INTERVAL_MS = 5000

describe('conflict completion refresh', () => {
  it('subscribes to real completion events scoped to the same flow', () => {
    expect(GATE_RUN_EVENTS).toContain('git_pending_changed')
    expect(GATE_RUN_EVENTS).toContain('git_finalize_done')
    expect(gateRunEventMatches({ groupId: 'other' }, { flowId: 'flow' })).toBe(false)
  })

  it('recovers a missed event while waiting, without overlapping reads, and stops on completion', async () => {
    const clock = fakeClock()
    const waiting = ref(false)
    let finish!: () => void
    const reload = vi.fn(() => new Promise<void>((resolve) => { finish = resolve }))
    const scope = effectScope()
    scope.run(() => useGateRecoveryRefresh(() => waiting.value, reload))
    await clock.advance(RECOVERY_INTERVAL_MS * 2)
    expect(reload).not.toHaveBeenCalled()
    waiting.value = true
    await settle()
    await clock.advance(RECOVERY_INTERVAL_MS)
    expect(reload).toHaveBeenCalledTimes(1)
    await clock.advance(RECOVERY_INTERVAL_MS * 3)
    expect(reload).toHaveBeenCalledTimes(1)
    waiting.value = false
    finish()
    await settle()
    await clock.advance(RECOVERY_INTERVAL_MS * 2)
    expect(reload).toHaveBeenCalledTimes(1)
    scope.stop()
  })

  it('cancels its pending read when the component leaves', async () => {
    const clock = fakeClock()
    const reload = vi.fn(async () => true)
    const scope = effectScope()
    scope.run(() => useGateRecoveryRefresh(() => true, reload))
    scope.stop()
    await clock.advance(RECOVERY_INTERVAL_MS * 2)
    expect(reload).not.toHaveBeenCalled()
  })
})
