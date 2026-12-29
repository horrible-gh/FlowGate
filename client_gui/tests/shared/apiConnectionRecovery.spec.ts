import { afterEach, describe, expect, it, vi } from 'vitest'
import api from '@shared/api'
import { connectionLost } from '@shared/connectionStatus'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError, serviceUnavailable, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const stops: Array<() => void> = []
afterEach(() => { stops.splice(0).forEach((stop) => stop()) })

const probes = () => apiFake.requests.filter((request) => request.path === '/auth/connection-check')
const refreshes = () => apiFake.requests.filter((request) => request.path === '/auth/refresh')

function begin() {
  const clock = fakeClock()
  fixedRandom(0)
  return { clock, frames: projectEventFrames() }
}

/** A project event subscriber; the returned function counts how often it was told to read again. */
function subscriber(project = 'p') {
  const resync = vi.fn()
  stops.push(subscribeProjectEvents(project, { events: [], event() {}, resync }))
  return resync
}

/** A read answered 503 every time is sent again five times; after 9.5 s it fails and the recovery loop starts. */
async function exhaust(clock: FakeClock) {
  apiFake.on('GET /api/v1/list', serviceUnavailable())
  const result = api.get('/api/v1/list').catch((error) => error)
  await clock.advance(9_500)
  return result
}

describe('the recovery probe', () => {
  it('exhausts retries, probes at 5 s then 10 s, resyncs every open hub once and stops', async () => {
    const { clock, frames } = begin()
    const a = subscriber('a')
    const b = subscriber('b')
    frames.open()
    const probe = apiFake.on('GET /auth/connection-check', networkError(), apiFake.ok({ ok: true }))

    await exhaust(clock)
    await clock.advance(4_999)
    expect(probe.requests).toHaveLength(0)
    await clock.advance(1)
    expect(probe.requests).toHaveLength(1)
    await clock.advance(9_999)
    expect(a).not.toHaveBeenCalled()
    await clock.advance(1)

    expect(a).toHaveBeenCalledTimes(1)
    expect(b).toHaveBeenCalledTimes(1)
    expect(frames.events.connections).toHaveLength(2)
    expect(probe.requests[0]).toMatchObject({ method: 'GET', path: '/auth/connection-check' })
    await clock.advance(100_000)
    expect(probe.requests).toHaveLength(2)
  })

  it.each([401, 403, 404, 422, 500])('does not probe for status %s', async (status) => {
    const { clock } = begin()
    const probe = apiFake.on('GET /auth/connection-check', apiFake.ok({}))
    const list = apiFake.on('GET /api/v1/list', httpError(status))

    // Mark the refresh as already attempted to isolate the terminal response contract.
    await api.get('/api/v1/list', { _retry: true } as never).catch(() => {})
    await clock.advance(100_000)

    expect(list.requests).toHaveLength(1)
    expect(probe.requests).toHaveLength(0)
  })

  it('merges concurrent failures into one loop and recovers on an ordinary read', async () => {
    const { clock, frames } = begin()
    const resync = subscriber()
    frames.open()
    const probe = apiFake.on('GET /auth/connection-check', networkError())
    apiFake.on('GET /api/v1/a', serviceUnavailable())
    apiFake.on('GET /api/v1/b', serviceUnavailable())

    const requests = Promise.all([api.get('/api/v1/a').catch(() => {}), api.get('/api/v1/b').catch(() => {})])
    await clock.advance(15_500)
    await requests
    expect(probe.requests).toHaveLength(1)
    const ordinary = apiFake.on('GET /api/v1/ok', apiFake.ok({}))
    // While lost, reads wait in the gate; the one sent 30 s after the loss ends it.
    await clock.advance(15_000)
    expect(probe.requests).toHaveLength(2)
    const ok = api.get('/api/v1/ok')
    await clock.advance(10_000)
    await ok

    expect(ordinary.requests).toHaveLength(1)
    expect(resync).toHaveBeenCalledTimes(1)
    await clock.advance(100_000)
    expect(probe.requests).toHaveLength(2)
  })

  it.each(['online', 'focus', 'visibilitychange'])('keeps probing after %s until an actual response succeeds', async (name) => {
    const { clock, frames } = begin()
    const resync = subscriber()
    frames.open()
    apiFake.on('GET /auth/connection-check', networkError(), apiFake.ok({}))
    await exhaust(clock)

    if (name === 'visibilitychange') pageVisibility().show()
    else window.dispatchEvent(new Event(name))
    expect(resync).toHaveBeenCalledTimes(1)
    await clock.advance(5_000)
    expect(probes()).toHaveLength(1)
    await clock.advance(10_000)

    expect(probes()).toHaveLength(2)
    expect(resync).toHaveBeenCalledTimes(2)
    await clock.advance(100_000)
    expect(probes()).toHaveLength(2)
  })

  it.each([false, true])('resyncs before SSE opens, then catches up on open (previously opened: %s)', async (opened) => {
    const { clock, frames } = begin()
    const resync = subscriber()
    if (opened) {
      frames.open()
      frames.events.latest().fail()
    }
    apiFake.on('GET /auth/connection-check', apiFake.ok({}))

    await exhaust(clock)
    await clock.advance(5_000)

    // An interrupted stream was already opened again once by the hub; the recovery replaces that one too.
    expect(frames.events.connections).toHaveLength(opened ? 3 : 2)
    expect(frames.connections()).toEqual([frames.events.latest()])
    expect(resync).toHaveBeenCalledTimes(1)
    await clock.advance(30_000)
    expect(resync).toHaveBeenCalledTimes(1)
    frames.events.latest().open()
    expect(resync).toHaveBeenCalledTimes(2)
  })

  it.each([false, true])('refreshes an expired probe token (transient refresh failure: %s)', async (transient) => {
    const { clock, frames } = begin()
    signedIn({ accessToken: 'access-old', refreshToken: 'refresh-old' })
    const resync = subscriber()
    frames.open()
    const tokens = apiFake.ok({ access_token: 'access-new', refresh_token: 'refresh-new' })
    if (transient) {
      apiFake.on('GET /auth/connection-check', unauthorized(), unauthorized(), apiFake.ok({}))
      apiFake.on('POST /auth/refresh', networkError(), tokens)
    } else {
      apiFake.on('GET /auth/connection-check', unauthorized(), apiFake.ok({}))
      apiFake.on('POST /auth/refresh', tokens)
    }

    await exhaust(clock)
    await clock.advance(5_000)
    if (transient) {
      expect(resync).not.toHaveBeenCalled()
      expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-old')
      await clock.advance(10_000)
    }

    expect(refreshes()).toHaveLength(transient ? 2 : 1)
    expect(probes()[0]!.authorization).toBe('Bearer access-old')
    expect(probes().at(-1)!.authorization).toBe('Bearer access-new')
    expect(resync).toHaveBeenCalledTimes(1)
    const count = probes().length
    await clock.advance(100_000)
    expect(probes()).toHaveLength(count)
  })

  it.each(['ERR_NETWORK', 'ECONNABORTED', 'ETIMEDOUT'])('starts after exhausted %s', async (code) => {
    const { clock } = begin()
    const probe = apiFake.on('GET /auth/connection-check', apiFake.ok({}))
    let request: Promise<unknown>
    if (code === 'ERR_NETWORK') {
      apiFake.on('GET /api/v1/list', networkError())
      request = api.get('/api/v1/list').catch((error) => error)
      await clock.advance(9_500)
    } else {
      // A timed-out read is sent again once, after 500 ms; the second time out ends it.
      apiFake.on('GET /api/v1/list', apiFake.hold().reply)
      request = api.get('/api/v1/list', { timeout: 1_000, transitional: { clarifyTimeoutError: code === 'ETIMEDOUT' } })
        .catch((error) => error)
      await clock.advance(1_000 + 500 + 1_000)
    }

    await expect(request).resolves.toMatchObject({ code })
    expect(probe.requests).toHaveLength(0)
    await clock.advance(5_000)
    await settle()

    expect(probe.requests).toHaveLength(1)
  })

  it.each(['post', 'patch', 'delete'] as const)('probes after %s fails without replaying the write', async (method) => {
    const { clock } = begin()
    const probe = apiFake.on('GET /auth/connection-check', apiFake.ok({}))
    const write = apiFake.on(`${method.toUpperCase()} /api/v1/write`, serviceUnavailable())

    await api.request({ method, url: '/api/v1/write' }).catch(() => {})
    await clock.advance(5_000)

    expect(probe.requests).toHaveLength(1)
    expect(probe.requests[0]).toMatchObject({ method: 'GET', path: '/auth/connection-check' })
    expect(write.requests).toHaveLength(1)
  })
})

describe('the connection state', () => {
  it('sets connectionLost when a read fails after its retries, and the next successful read clears it', async () => {
    const { clock } = begin()
    apiFake.on('GET /auth/connection-check', networkError())
    apiFake.on('GET /api/v1/list', networkError())

    const failing = api.get('/api/v1/list').catch((error) => error)
    await clock.advance(9_500)
    await expect(failing).resolves.toMatchObject({ code: 'ERR_NETWORK' })
    expect(connectionLost.value).toBe(true)
    apiFake.on('GET /api/v1/list', apiFake.ok({}))
    // While lost, reads wait in the gate; one goes out 30 s after the loss.
    await clock.advance(21_000)
    const next = api.get('/api/v1/list')
    await clock.advance(10_000)
    await next

    expect(connectionLost.value).toBe(false)
  })
})
