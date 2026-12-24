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
  createModel, createTab, expiredSession, owner, quotaStorage, seedRecord, X, Y, type Model,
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

  it('a mode change whose void no server answers sends nothing and keeps the earlier identity', async () => {
    seedRecord(m); const t = createTab(m)
    m.state.voidFailure = true
    await t.click('all')
    expect(m.sent).toEqual([]); expect(m.generated).toEqual([]); expect(t.store.read(owner).kind).toBe('pending')
    expect(t.states.f.error).toMatchObject({ stage: 'command_lookup' })
  })

  it('a mode change on a server that cannot void goes on, and the earlier identity stays journaled', async () => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    m.state.delivery = true; m.state.legacy = true
    expect(await t.click('all')).toBe(true)
    expect(m.generated).toEqual([X, Y]); expect(m.arrived).toEqual([Y])
    expect(t.store.orphans(owner).map((orphan) => orphan.commandRequestId)).toEqual([X])
  })

  it.each(ELAPSED)('an elapsed record (%s) of an accepted command consumes the click, and the next click is a new command', async (_label, elapsed) => {
    seedRecord(m); m.accept(X)
    clock.setNow(clock.now() + elapsed)
    const t = createTab(m)
    await t.click()
    expect(m.sent).toEqual([]); expect(m.events).toBe(1); expect(t.armed).toHaveLength(1); expect(t.prepare).not.toHaveBeenCalled()
    await t.click()
    expect(m.generated).toEqual([Y]); expect(m.events).toBe(2)
  })

  it.each(ELAPSED)('an elapsed undelivered identity is reused exactly once (%s)', async (_label, elapsed) => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + elapsed); m.state.delivery = true; await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X]); expect(m.events).toBe(1)
  })

  it('an elapsed record whose lookup no server answers sends nothing until the lookup succeeds', async () => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    const undelivered = m.sent.length
    clock.setNow(clock.now() + 30 * DAY_MS); m.state.lookup = 'failed'
    await t.click()
    expect(m.sent).toHaveLength(undelivered); expect(m.generated).toEqual([X]); expect(t.states.f.error).toMatchObject({ stage: 'command_lookup' })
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

  it.each([false, true])('one click of the other mode voids the earlier identity or connects to it (accepted=%s)', async (accepted) => {
    seedRecord(m); if (accepted) m.accept(X)
    const t = createTab(m)
    expect(await t.click('all')).toBe(!accepted)
    expect(m.sent).toEqual(accepted ? [] : [Y]); expect(m.events).toBe(1)
    expect(t.armed).toHaveLength(1); expect(t.states.f.error).toBeNull()
    expect(t.store.read(owner).kind).toBe('empty')
    expect(m.registry.get(X) === 'void').toBe(!accepted)
  })

  it.each([403, 404, 409, 422])('a retransmission refused with HTTP %i is told, and the earlier tries are voided so they never run', async (status) => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    clock.setNow(clock.now() + 30 * DAY_MS); m.state.delivery = true; m.state.response = status
    await t.click()
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X])
    expect(t.states.f.error).toMatchObject({ outcome: 'rejected', status })
    expect(m.registry.get(X)).toBe('void'); expect(t.store.read(owner).kind).toBe('empty'); expect(t.store.orphans(owner)).toEqual([])
    expect(t.armed).toEqual([]); expect(m.events).toBe(0)
  })

  it('a refused retransmission whose void is not answered keeps the identity', async () => {
    const t = createTab(m); m.state.delivery = false; await t.click()
    m.state.delivery = true; m.state.response = 403; m.state.voidFailure = true
    await t.click()
    expect(t.states.f.error?.outcome).toBe('rejected')
    expect(t.store.read(owner)).toMatchObject({ kind: 'pending', record: { commandRequestId: X, state: 'unconfirmed' } })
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
    expect(t.store.read(owner)).toMatchObject({ kind: 'pending', record: { state: 'unconfirmed' } })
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

  it('the background only looks up, shows nothing, and stops on close', async () => {
    seedRecord(m); const t = createTab(m); await t.read()
    expect(t.states.f.error).toBeNull()
    const before = getCount()
    // The re-lookups double from the first interval: 15 s, 30 s and 60 s.
    await clock.advance(ORPHAN_RECHECK_MS * (1 + 2 + 4)); await settle(2)
    expect(getCount()).toBeGreaterThan(before); expect(m.sent).toEqual([])
    t.close(); await settle()
    const afterClose = getCount()
    await clock.advance(ORPHAN_RECHECK_MAX_MS); await settle(2)
    expect(getCount()).toBe(afterClose)
  })

  it('a corrupt record never stops the click, and the identity it hid is voided through the journal', async () => {
    const t = createTab(m); m.state.delivery = false; await t.click(); m.state.delivery = true
    localStorage.setItem(runCommandKey(owner), '{broken')
    expect(await t.click()).toBe(true)
    expect(m.registry.get(X)).toBe('void'); expect(m.arrived).toEqual([Y]); expect(m.events).toBe(1)
    expect(t.states.f.error).toBeNull(); expect(localStorage.getItem(runCommandKey(owner))).toBeNull()
  })

  it('a full quota never stops the click: every try carries the one identity the tab remembers, and the server runs it once', async () => {
    const t = createTab(m, { store: m.store(quotaStorage()) })
    m.state.delivery = false; await t.click()
    expect(m.sent.length).toBeGreaterThan(1); expect(new Set(m.sent)).toEqual(new Set([X]))
    m.state.delivery = true
    expect(await t.click()).toBe(true)
    expect(m.arrived).toEqual([X]); expect(m.generated).toEqual([X]); expect(m.events).toBe(1)
    expect(t.states.f.error).toBeNull(); expect(t.store.read(owner).kind).toBe('empty')
    // The browser stored none of these; the check after each test is for a storage that works.
    expect(m.durable.some(Boolean)).toBe(false); m.durable.length = 0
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
