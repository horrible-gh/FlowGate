import { describe, expect, it } from 'vitest'
import api, { postRequest } from '@shared/api'
import { HOLD_MAX_MS, PASS_EVERY_MS, createConnectionGate } from '@shared/connectionGate'
import { connectionLost } from '@shared/connectionStatus'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('createConnectionGate', () => {
  it('lets every request through while the connection is up', () => {
    const gate = createConnectionGate(() => false)

    expect(gate.admit()).toBe('send')
    expect(gate.waiting()).toBe(0)
  })

  it('holds requests while lost and sends them all when the connection is back', async () => {
    fakeClock()
    let lost = true
    const gate = createConnectionGate(() => lost)
    gate.lost()

    const first = gate.admit() as Promise<string>
    const second = gate.admit() as Promise<string>
    expect(gate.waiting()).toBe(2)
    lost = false
    gate.open()

    await expect(first).resolves.toBe('send')
    await expect(second).resolves.toBe('send')
    expect(gate.waiting()).toBe(0)
  })

  it('fails a request held for HOLD_MAX_MS, and sends one for real once every PASS_EVERY_MS', async () => {
    const clock = fakeClock()
    const gate = createConnectionGate(() => true)
    gate.lost()
    const verdicts: string[] = []
    const ask = () => void (gate.admit() as Promise<string>).then((verdict) => verdicts.push(verdict))

    ask()
    await clock.advance(HOLD_MAX_MS)
    expect(verdicts).toEqual(['fail'])
    // Still within PASS_EVERY_MS of the loss.
    await clock.advance(PASS_EVERY_MS - 2 * HOLD_MAX_MS)
    ask()
    await clock.advance(HOLD_MAX_MS - 1)
    expect(verdicts).toEqual(['fail'])
    await clock.advance(1)
    expect(verdicts).toEqual(['fail', 'send'])
    // The next one waits for the next PASS_EVERY_MS again.
    ask()
    await clock.advance(HOLD_MAX_MS)
    expect(verdicts).toEqual(['fail', 'send', 'fail'])
  })

  it('lets a cancelled request go on at once, because axios rejects it as cancelled', async () => {
    fakeClock()
    const gate = createConnectionGate(() => true)
    const controller = new AbortController()
    const held = gate.admit(controller.signal) as Promise<string>

    controller.abort()

    await expect(held).resolves.toBe('send')
    expect(gate.waiting()).toBe(0)
    expect(gate.admit(controller.signal)).toBe('send')
  })
})

// A read that fails after its retries (5 sends again, 9.5 s with the random wait fixed to zero) starts the recovery loop.
async function loseConnection(clock: FakeClock) {
  fixedRandom(0)
  apiFake.on('GET /auth/connection-check', networkError())
  const first = apiFake.on('GET /api/v1/first', networkError())
  const outcome = api.get('/api/v1/first').catch((error) => error)
  await clock.advance(9_500)
  await outcome
  expect(first.requests).toHaveLength(6)
  expect(connectionLost.value).toBe(true)
}

describe('reads while the connection is lost', () => {
  it('does not send reads while lost, and a held read fails after HOLD_MAX_MS without being sent', async () => {
    const clock = fakeClock()
    await loseConnection(clock)
    const notifications = apiFake.on('GET /api/v1/notifications', apiFake.ok({ items: [] }))
    const activeRuns = apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ items: [] }))

    const polls = [
      api.get('/api/v1/notifications').catch((error) => error),
      api.get('/api/v1/ai-invoke/active-all').catch((error) => error),
    ]
    await clock.advance(HOLD_MAX_MS)
    const errors = await Promise.all(polls)
    await settle()

    errors.forEach((error) => expect(error).toMatchObject({ code: 'ERR_NETWORK' }))
    expect(notifications.requests).toHaveLength(0)
    expect(activeRuns.requests).toHaveLength(0)
    await restoreConnection(clock)
  })

  it('sends held reads at once when the probe finds the connection back', async () => {
    const clock = fakeClock()
    await loseConnection(clock)
    const list = apiFake.on('GET /api/v1/list', apiFake.ok({ ok: 1 }))

    const held = api.get('/api/v1/list')
    await clock.advance(1_000)
    await settle()
    expect(list.requests).toHaveLength(0)
    apiFake.on('GET /auth/connection-check', apiFake.ok({}))
    // The probe runs 5 s after the loss.
    await clock.advance(4_000)

    await expect(held).resolves.toMatchObject({ data: { ok: 1 } })
    expect(list.requests).toHaveLength(1)
    expect(connectionLost.value).toBe(false)
  })

  it('sends one read for real once every PASS_EVERY_MS, and its success ends the loss', async () => {
    const clock = fakeClock()
    await loseConnection(clock)
    await clock.advance(PASS_EVERY_MS - HOLD_MAX_MS + 500)
    const list = apiFake.on('GET /api/v1/list', apiFake.ok({}))

    const passed = api.get('/api/v1/list')
    await clock.advance(HOLD_MAX_MS)
    await passed

    expect(list.requests).toHaveLength(1)
    expect(connectionLost.value).toBe(false)
  })

  it('never holds a write', async () => {
    const clock = fakeClock()
    await loseConnection(clock)
    const turn = apiFake.on('POST /api/v1/turn', apiFake.ok({}))

    await postRequest('/api/v1/turn', {})

    expect(turn.requests).toHaveLength(1)
    await restoreConnection(clock)
  })
})
