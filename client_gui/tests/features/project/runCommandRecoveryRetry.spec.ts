import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createRunResultWatch } from '@/features/ai/runResult/runResultWatch'
import { ORPHAN_RECHECK_MAX_MS, ORPHAN_RECHECK_MS } from '@/features/designer/center/run/flowRunControl'
import { runCommandKey, STALE_AFTER_MS } from '@/features/designer/center/run/runCommandStore'
import {
  createModel, createTab, expiredSession, getRetryWaitMs, owner, quotaStorage, seedRecord, X, Y, type Model,
} from '@testkit/seed/features/project/runFixtures'

const DAY_MS = 24 * 60 * 60_000
const ELAPSED: Array<[string, number]> = [
  ['just past the stale limit', STALE_AFTER_MS + 1],
  ['one day and a millisecond', DAY_MS + 1],
  ['thirty days', 30 * DAY_MS],
]
const getCount = () => apiFake.requests.filter((request) => request.method === 'GET').length

let clock: FakeClock
let m: Model

beforeEach(() => {
  fixedRandom(0)
  clock = fakeClock()
  m = createModel(clock)
})

afterEach(async () => {
  expect(m.durable.every(Boolean)).toBe(true)
  m.closeTabs()
  await restoreConnection(clock)
  clock.restore()
})

describe('run command recovery across mode changes, elapsed time and deployments', () => {
  it('a mode change voids the undelivered identity before the full command, and a late arrival is tombstoned', async () => {
    seedRecord(m); const t = createTab(m)
    await t.click('all')
    expect(m.registry.get(X)).toBe('void'); expect(m.arrived).toEqual([Y])
    expect(m.generated).toEqual([Y]); expect((m.registry.get(Y) as { mode: string }).mode).toBe('full')
    const events = m.events
    expect(m.accept(X)).toBe('void'); expect(m.events).toBe(events)
  })

  it.each(['failed', 'legacy'] as const)('a mode change whose void fails (%s) blocks every start', async (failure) => {
    seedRecord(m); const t = createTab(m)
    m.state.voidFailure = failure === 'failed'; m.state.legacy = failure === 'legacy'
    await t.click('all')
    expect(m.sent).toEqual([]); expect(m.generated).toEqual([]); expect(t.store.read(owner).kind).toBe('pending')
  })

  it.each(ELAPSED)('an elapsed record (%s) is never cleared or given a new identity, and the found command consumes the click', async (_label, elapsed) => {
    const t = createTab(m); m.state.response = 'timeout'; await t.click()
    clock.setNow(clock.now() + elapsed)
    expect(t.store.read(owner).kind).toBe('pending')
    const posts = m.sent.length, events = m.events
    await t.click()
    expect(m.sent.length).toBe(posts); expect(m.events).toBe(events); expect(m.generated).toEqual([X]); expect(t.prepare).toHaveBeenCalledTimes(1)
    m.state.response = 'ok'; await t.click()
    expect(m.generated).toEqual([X, Y]); expect(m.events).toBe(events + 1)
  })

  it.each(ELAPSED)('an elapsed undelivered identity is reused exactly once (%s)', async (_label, elapsed) => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + elapsed); m.state.delivery = true; await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X]); expect(m.events).toBe(1)
  })

  it('an elapsed record with a failed lookup blocks the start until the lookup succeeds', async () => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + 30 * DAY_MS); m.state.lookup = 'failed'
    await t.click('next', getRetryWaitMs())
    expect(m.sent).toEqual([X]); expect(m.generated).toEqual([X]); expect(t.states.f.commandRecovery?.key).toBe('stale')
    m.state.lookup = 'ok'; m.state.delivery = true; await t.click()
    expect(m.arrived).toEqual([X]); expect(m.events).toBe(1)
  })

  it.each([false, true])('an elapsed read only looks the command up (found=%s)', async (found) => {
    seedRecord(m); if (found) m.accept(X)
    clock.setNow(clock.now() + 30 * DAY_MS)
    const t = createTab(m); await t.read()
    expect(m.sent).toEqual([]); expect(m.generated).toEqual([])
    expect(t.armed).toHaveLength(found ? 1 : 0)
    expect(t.store.read(owner).kind).toBe(found ? 'empty' : 'pending')
  })

  it.each([false, true])('an explicit stale void returns voided or accepted (accepted=%s)', async (accepted) => {
    seedRecord(m); clock.setNow(clock.now() + STALE_AFTER_MS + 1)
    const t = createTab(m); m.state.lookup = 'failed'
    await t.read(getRetryWaitMs())
    if (accepted) m.accept(X)
    m.state.lookup = 'ok'
    await t.states.f.commandRecovery!.voidPrevious!()
    await settle(2)
    expect(t.store.read(owner).kind).toBe('empty'); expect(m.sent).toEqual([])
    expect(t.armed).toHaveLength(accepted ? 1 : 0)
    expect(m.registry.get(X) === 'void').toBe(!accepted)
  })

  it.each([401, 403, 404, 409, 422])('a retransmission refused with HTTP %i cannot resolve the earlier uncertainty', async (status) => {
    if (status === 401) expiredSession()
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + 30 * DAY_MS); m.state.delivery = true; m.state.response = status
    await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X])
    expect(t.store.read(owner)).toMatchObject({ kind: 'pending', record: { commandRequestId: X, attempts: 2 } })
    expect(t.armed).toEqual([]); expect(m.events).toBe(0)
  })

  it.each([401, 403, 422])('a delayed first acceptance wins over a retry refused with HTTP %i', async (status) => {
    if (status === 401) expiredSession()
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + DAY_MS); m.state.delivery = true; m.state.response = status
    m.state.beforeAnswer = (cid) => { m.accept(cid) }
    await t.click()
    expect(m.generated).toEqual([X]); expect(m.events).toBe(1)
    expect(t.store.read(owner).kind).toBe('empty'); expect(t.armed).toHaveLength(1)
  })

  it('an old server reuses the identity and never arms an unconfirmed command, and the upgraded server answers by found', async () => {
    const t = createTab(m); m.state.legacy = true; m.state.response = 'timeout'
    await t.click(); await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X, X]); expect(t.armed).toEqual([])
    expect(t.store.read(owner)).toMatchObject({ kind: 'pending', record: { state: 'legacy_unconfirmed' } })
    m.state.legacy = false; m.accept(X) // A delayed transmission accepted by the upgraded server.
    await t.click()
    expect(m.sent).toEqual([X, X]); expect(t.armed).toHaveLength(1)
  })

  it('a first conflict stays pending, and a voided answer resolves it', async () => {
    const t = createTab(m); m.state.response = 409; m.state.startCode = 'command_request_conflict'
    await t.click()
    expect(t.states.f.error?.outcome).toBe('rejected')
    expect(t.store.read(owner).kind).toBe('pending'); expect(m.generated).toEqual([X])
    m.state.startCode = 'command_request_voided'; await t.click()
    expect(t.store.read(owner).kind).toBe('empty'); expect(m.generated).toEqual([X]); expect(t.armed).toEqual([])
  })

  it('an upgraded server answering not_found resends the identity retained from the old server', async () => {
    const t = createTab(m); m.state.legacy = true; m.state.response = 'timeout'; await t.click()
    m.state.legacy = false; m.state.response = 'ok'; await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X, X]); expect(t.store.read(owner).kind).toBe('empty')
  })

  it('a successful response from an old server keeps the heuristic arm, and a command block arms directly', async () => {
    const t = createTab(m); m.state.legacy = true
    await t.click()
    expect(t.arms).toHaveLength(1); expect(t.armed).toEqual([])
    expect(t.store.read(owner).kind).toBe('empty')
    m.state.legacy = false; await t.click()
    expect(t.armed).toHaveLength(1)
  })

  it('the stale backoff only looks up, exposes an explicit void, and stops on close', async () => {
    seedRecord(m); const t = createTab(m); await t.read()
    await clock.advance(STALE_AFTER_MS); await settle(2)
    expect(t.states.f.commandRecovery?.key).toBe('stale'); expect(t.states.f.commandRecovery?.voidPrevious).toBeTypeOf('function')
    const before = getCount()
    // The re-lookups double from the first interval: 15 s, 30 s and 60 s.
    await clock.advance(ORPHAN_RECHECK_MS * (1 + 2 + 4)); await settle(2)
    expect(getCount()).toBeGreaterThan(before); expect(m.sent).toEqual([])
    t.close(); await settle()
    const afterClose = getCount()
    await clock.advance(ORPHAN_RECHECK_MAX_MS); await settle(2)
    expect(getCount()).toBe(afterClose)
  })

  it('a corrupt record blocks the identity and the start until an explicit discard', async () => {
    const t = createTab(m); localStorage.setItem(runCommandKey(owner), '{broken')
    await t.click()
    expect(m.generated).toEqual([]); expect(m.sent).toEqual([])
    expect(localStorage.getItem(runCommandKey(owner))).toBe('{broken')
    await t.states.f.commandRecovery!.discardCorrupt!()
    await t.click()
    expect(m.events).toBe(1)
  })

  it('a quota failure before the HTTP call never downgrades to an identity-free POST', async () => {
    const t = createTab(m, { store: m.store(quotaStorage()) })
    await t.click()
    expect(m.sent).toEqual([]); expect(t.states.f.error?.outcome).toBe('failed')
  })

  it('arming a command restores the exact run and sequence', async () => {
    const load = vi.fn(() => new Promise<never>(() => {}))
    const results = createRunResultWatch({ load })
    results.armCommand('f', { runId: 'run_exact', commandSeq: 81 })
    expect(load).toHaveBeenCalledWith('run_exact', 81)
    const snapshot = results.persisted()
    const restored = createRunResultWatch({ load })
    restored.restore(snapshot.watches, snapshot.seen)
    expect(restored.persisted().watches).toEqual([{ flowId: 'f', runId: 'run_exact', commandSeq: 81, afterSeq: 0 }])
    restored.dispose(); results.dispose()
  })
})
