// Finds out where a request that the server never answers is given up, without waiting in real time.
import api from '@shared/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

export interface TimedRequest {
  method: string
  /** The path with an optional query, as the caller writes it. */
  url: string
  data?: unknown
  /** A time limit the caller sets itself. */
  timeout?: number
}

export interface TimeoutOutcome {
  /** The request was already given up one millisecond before `limit`. */
  giveUpBeforeLimit: boolean
  /** The request was given up exactly at `limit`. */
  giveUpAtLimit: boolean
}

// A read that timed out is sent again after this wait (the random part of the wait is fixed to zero).
const RESEND_WAIT_MS = 500

/**
 * Sends the request to a server that never answers and reports whether it was given up exactly `limit` ms later.
 * A read is given up when it is sent again; any other verb is given up when it fails with ECONNABORTED.
 * The caller starts the fake clock first.
 */
export async function probeTimeout(clock: FakeClock, request: TimedRequest, limit: number): Promise<TimeoutOutcome> {
  const verb = request.method.toUpperCase()
  const route = apiFake.on(`${verb} ${request.url.split('?')[0]}`, apiFake.hold().reply)
  fixedRandom(0)
  let failure: string | undefined
  void api
    .request({
      method: request.method,
      url: request.url,
      data: request.data,
      ...(request.timeout === undefined ? {} : { timeout: request.timeout }),
    })
    .then(() => { failure = 'answered' }, (error: { code?: string }) => { failure = error.code ?? 'rejected' })

  if (verb === 'GET') {
    await clock.advance(limit + RESEND_WAIT_MS - 1)
    const early = route.requests.length > 1
    await clock.advance(1)
    return { giveUpBeforeLimit: early, giveUpAtLimit: route.requests.length === 2 }
  }

  await clock.advance(limit - 1)
  await settle()
  const early = failure !== undefined
  await clock.advance(1)
  await settle()
  const onTime = failure === 'ECONNABORTED'
  await restoreConnection(clock)
  return { giveUpBeforeLimit: early, giveUpAtLimit: onTime }
}
