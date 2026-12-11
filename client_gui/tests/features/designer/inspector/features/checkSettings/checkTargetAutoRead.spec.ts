import { beforeEach, describe, expect, it } from 'vitest'
import { MERGE_TARGET_CACHE_MS, TARGET_RETRY_DELAYS_MS } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  CHECK_TARGET_LIST,
  checkTargetServer,
  mountCheck,
  optionNames,
  refresh,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const show = () => mountCheck(() => server.target)
const LIST = CHECK_TARGET_LIST
const TARGET_STATE = '[data-test="check-settings-target-state"]'

async function step(clock: FakeClock, ms: number) {
  await clock.advance(ms)
  await settle()
}

describe('automatic re-read after a lookup timeout', () => {
  it('re-reads with growing waits, without the refresh option, and the confirmed list ends the error and the re-reads', async () => {
    const clock = fakeClock()
    server.lookupFails('timeout')
    const { w } = await show()
    expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
    const first = server.reads().length
    await step(clock, TARGET_RETRY_DELAYS_MS[0] - 1)
    expect(server.reads()).toHaveLength(first)
    await step(clock, 1)
    expect(server.reads()).toHaveLength(first + 1)
    expect(server.reads().at(-1)?.query).not.toHaveProperty('refresh_merge_targets')
    // still timing out: a longer wait
    await step(clock, TARGET_RETRY_DELAYS_MS[1] - 1)
    expect(server.reads()).toHaveLength(first + 1)
    // the server's computation has ended
    server.raw.merge_target_options = [...LIST]
    server.targets(null)
    await step(clock, 1)
    expect(server.reads()).toHaveLength(first + 2)
    expect(optionNames(w)).toEqual(LIST)
    expect(w.find(TARGET_STATE).exists()).toBe(false)
    expect(w.find('[data-test="check-settings-refresh"]').exists()).toBe(false)
    await step(clock, 120_000)
    expect(server.reads()).toHaveLength(first + 2)
    expect(server.writes()).toEqual([])
  })

  it('stops after the last wait, leaving the refresh button', async () => {
    const clock = fakeClock()
    server.lookupFails('failed')
    const { w } = await show()
    const first = server.reads().length
    for (const delay of TARGET_RETRY_DELAYS_MS) await step(clock, delay)
    expect(server.reads()).toHaveLength(first + TARGET_RETRY_DELAYS_MS.length)
    await step(clock, MERGE_TARGET_CACHE_MS)
    expect(server.reads()).toHaveLength(first + TARGET_RETRY_DELAYS_MS.length)
    expect(refresh(w).attributes('disabled')).toBeUndefined()
    expect(server.writes()).toEqual([])
  })

  it('does not re-read a card the Inspector left', async () => {
    const clock = fakeClock()
    server.lookupFails('timeout')
    const { w } = await show()
    const first = server.reads().length
    w.unmount()
    await settle()
    await step(clock, 120_000)
    expect(server.reads()).toHaveLength(first)
  })
})
