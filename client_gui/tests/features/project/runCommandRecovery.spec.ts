import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { deferred } from '@testkit/time/deferred'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { clearStoredAuth } from '@/core/auth/logout'
import { createRunFailurePublisher } from '@/features/designer/shell/runFailureToast'
import {
  createModel, createTab, expiredSession, getRetryWaitMs, owner, seedRecord, X, Y, type Model,
} from '@testkit/seed/features/project/runFixtures'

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

describe('run command recovery after a transport failure', () => {
  it.each(['run', 'none', 'unread'] as const)('a discarded accepted response leaves the start unconfirmed and connects only when found (baseline %s)', async (baseline) => {
    const t = createTab(m, { baseline })
    m.state.response = 'timeout'
    expect(await t.click()).toBe(false)
    expect(t.states.f.error).toMatchObject({ outcome: 'unconfirmed', baseline: { state: baseline }, transport: 'no_response', responseStatus: null, commandRequestId: X })
    expect(t.armed).toEqual([]); expect(t.arms).toEqual([])
    const before = m.sent.length
    await t.click()
    expect(m.sent.length).toBe(before); expect(t.prepare).toHaveBeenCalledTimes(1)
    expect(t.armed).toEqual([{ commandRequestId: X, runId: 'run_1', commandSeq: 10, replayed: true }])
    expect(t.load).toHaveBeenCalledWith('run_1', 10); expect(m.events).toBe(1)
    expect(t.store.read(owner).kind).toBe('empty'); expect(t.states.f.commandRecovery?.key).toBe('confirmed')
    m.state.response = 'ok'; await t.click()
    expect(m.arrived).toEqual([X, Y]); expect(m.generated).toEqual([X, Y]); expect(m.events).toBe(2)
  })

  it.each([false, true])('observation changes alone never prove acceptance (settled=%s)', async (settled) => {
    const t = createTab(m); m.state.delivery = false
    await t.click(); m.state.currentSeq = settled ? 999 : 333
    await t.read()
    expect(t.armed).toEqual([]); expect(t.arms).toEqual([])
    expect(t.results.state.resultOpen).toBe(false); expect(t.store.read(owner).kind).toBe('pending')
    expect(m.events).toBe(0)
  })

  it('another logical command or actor at the same moment cannot satisfy the pending identity', async () => {
    const t = createTab(m); seedRecord(m); m.accept(Y)
    await t.read()
    expect(t.armed).toEqual([]); expect(t.results.state.resultOpen).toBe(false)
    expect(t.store.read(owner).kind).toBe('pending')
  })

  it.each([400, 401, 403, 404, 409, 422])('a first HTTP %i refusal is rejected and resolves the first transmission', async (status) => {
    if (status === 401) expiredSession()
    const t = createTab(m); m.state.response = status
    await t.click()
    expect(t.states.f.error?.outcome).toBe('rejected'); expect(t.states.f.error?.outcome).not.toBe('unconfirmed')
    expect(t.store.read(owner).kind).toBe('empty'); expect(m.events).toBe(0)
  })

  it.each([408, 500, 502, 503, 504, 'timeout'] as const)('a %s answer leaves the start unconfirmed with the record kept and never arms', async (response) => {
    const t = createTab(m); m.state.response = response
    await t.click()
    expect(t.states.f.error?.outcome).toBe('unconfirmed'); expect(t.states.f.error?.outcome).not.toBe('rejected')
    expect(t.store.read(owner).kind).toBe('pending'); expect(t.armed).toEqual([]); expect(t.arms).toEqual([])
  })

  it('an unreadable 201 differs from a missing response and keeps the request ID', async () => {
    const t = createTab(m); m.state.response = 'unreadable'
    await t.click()
    expect(t.states.f.error).toMatchObject({ code: 'run_response_unreadable', outcome: 'unconfirmed', transport: 'unreadable_2xx', responseStatus: 201, serverRequestId: 'response_id' })
    expect(t.diagnose).toHaveBeenCalledWith(expect.objectContaining({ transport: 'unreadable_2xx', responseStatus: 201, commandRequestId: X }))
    await t.click(); expect(t.load).toHaveBeenCalledWith('run_1', 10)
  })

  it('a prepare failure throws before any record or identity exists', async () => {
    const t = createTab(m); t.prepare.mockImplementation(() => { throw new Error('prepare') })
    await t.click()
    expect(m.generated).toEqual([]); expect(m.sent).toEqual([])
    expect(t.states.f.error).toMatchObject({ outcome: 'failed', stage: 'prepare' })
  })

  it.each(['pause', 'resume', 'stop'] as const)('%s keeps its classification and sends no identity', async (action) => {
    const t = createTab(m); m.state.response = 408
    expect(await t.ctl[action]('f')).toBe(false); await settle(2)
    expect(t.states.f.error?.outcome).toBe('unconfirmed'); expect(m.generated).toEqual([])
    const last = apiFake.requests.filter((request) => request.method === 'POST').at(-1)!
    expect(last.body).not.toHaveProperty('command_request_id')
  })

  it('a failed current read keeps the read failed while the record stays pending', async () => {
    const t = createTab(m); m.state.response = 'timeout'; m.state.currentStatus = 503
    await t.click()
    // The connection comes back with the probe; the read then waits through its GET retries.
    await restoreConnection(clock)
    await clock.advance(getRetryWaitMs())
    await settle(2)
    expect(t.states.f.readState).toBe('failed'); expect(t.store.read(owner).kind).toBe('pending')
  })

  it('retrying an undelivered start with a double click reuses its command identity', async () => {
    const t = createTab(m); m.state.delivery = false
    await t.click(); m.state.delivery = true
    expect(await t.clickTwice()).toEqual([true, false])
    expect(m.generated).toEqual([X]); expect(m.arrived).toEqual([X]); expect(m.events).toBe(1)
    expect(m.sent).toEqual([X, X])
    expect(t.store.read(owner).kind).toBe('empty')
  })

  it('a click while the retry of an undelivered start is in flight is refused, and only a click after it makes a new identity', async () => {
    const t = createTab(m); m.state.delivery = false
    await t.click(); m.state.delivery = true
    const gate = deferred<boolean>()
    t.prepare.mockImplementationOnce(() => gate.promise)
    const one = t.click()
    await waitUntil(() => expect(t.prepare).toHaveBeenCalledTimes(2))
    expect(await t.click()).toBe(false)
    expect(t.states.f.action).toBe('next')
    expect(t.store.read(owner)).toMatchObject({ kind: 'pending', record: { commandRequestId: X } })
    expect(m.generated).toEqual([X]); expect(m.sent).toEqual([X]); expect(m.arrived).toEqual([]); expect(m.events).toBe(0)
    gate.resolve(true)
    expect(await one).toBe(true)
    expect(t.states.f.action).toBeNull()
    expect(m.generated).toEqual([X]); expect(m.sent).toEqual([X, X]); expect(m.arrived).toEqual([X]); expect(m.events).toBe(1)
    expect(t.store.read(owner).kind).toBe('empty')
    expect(await t.click()).toBe(true)
    expect(m.generated).toEqual([X, Y]); expect(m.arrived).toEqual([X, Y]); expect(m.events).toBe(2)
  })

  it.each(['sending', 'unconfirmed'] as const)('a fresh read of a %s record only looks the command up and never starts one', async (pending) => {
    seedRecord(m, pending); m.accept(X)
    const t = createTab(m, { baseline: 'none' })
    await t.read()
    expect(m.sent).toEqual([]); expect(m.generated).toEqual([]); expect(t.prepare).not.toHaveBeenCalled()
    expect(t.armed).toHaveLength(1); expect(t.load).toHaveBeenCalledWith('run_1', 10)
    expect(t.store.read(owner).kind).toBe('empty')
  })

  it('a not-found sending record is retained with a stable failure publisher and the same identity on the next click', async () => {
    seedRecord(m, 'sending'); const t = createTab(m)
    await t.read()
    const first = t.states.f.error!
    const publisher = createRunFailurePublisher(); expect(publisher.accept(first)).toBe(true)
    await t.read(); expect(publisher.accept(t.states.f.error!)).toBe(false)
    expect(m.sent).toEqual([])
    await t.click()
    expect(m.arrived).toEqual([X]); expect(m.generated).toEqual([])
  })

  it('closing a tab and clearing stored auth keep the owner record, and another user cannot see it', async () => {
    seedRecord(m); const a = createTab(m); a.close()
    clearStoredAuth('kim')
    expect(m.store().read(owner).kind).toBe('pending')
    const other = createTab(m, { username: 'lee' }); await other.read()
    expect(other.armed).toEqual([])
    expect(m.store().read({ ...owner, username: 'lee' }).kind).toBe('empty')
    m.accept(X); const reopened = createTab(m); await reopened.read()
    expect(reopened.armed).toHaveLength(1); expect(m.sent).toEqual([])
  })

  it('another tab rereads the shared identity and resends only after the first tab resolves it', async () => {
    const a = createTab(m), b = createTab(m)
    m.state.response = 'timeout'; await a.click(); await b.click()
    expect(m.sent).toEqual([X]); expect(b.armed).toHaveLength(1); expect(m.events).toBe(1)
    m.state.response = 'ok'; await a.click()
    expect(m.arrived).toEqual([X, Y]); expect(m.events).toBe(2)
  })
})
