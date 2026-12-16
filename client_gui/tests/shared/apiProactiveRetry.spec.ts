import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  PROACTIVE_RETRY_BASE_MS,
  PROACTIVE_RETRY_MAX,
  PROACTIVE_RETRY_MAX_DELAY_MS,
  proactiveRetryDelayMs,
  startTokenAutoRefresh,
  stopTokenAutoRefresh,
} from '@shared/api'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, networkError, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { expiringToken } from '@testkit/seed/shared/expiringToken'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

// A proactive token refresh that failed without a verdict (network error, timeout, gateway error) is tried again with a
// doubling, capped wait and a bounded count, and the browser coming back online tries at once. A refresh the server
// rejected is not tried again, and every try goes through the one rotation in flight.

afterEach(() => {
  stopTokenAutoRefresh()
})

// The rotated token expires 60 seconds after the moment the server answers.
const freshTokens = (clock: FakeClock) => () => apiFake.ok({
  access_token: expiringToken(60, clock.now()),
  refresh_token: 'refresh-next',
})

function signIn(clock: FakeClock, lifetimeSeconds: number) {
  signedIn({ accessToken: expiringToken(lifetimeSeconds, clock.now()), refreshToken: 'refresh-1' })
}

describe('proactive refresh retries after a failure', () => {
  it('doubles the retry wait from the base and caps it', () => {
    expect(proactiveRetryDelayMs(1)).toBe(PROACTIVE_RETRY_BASE_MS)
    expect(proactiveRetryDelayMs(2)).toBe(PROACTIVE_RETRY_BASE_MS * 2)
    expect(proactiveRetryDelayMs(3)).toBe(PROACTIVE_RETRY_BASE_MS * 4)
    expect(proactiveRetryDelayMs(20)).toBe(PROACTIVE_RETRY_MAX_DELAY_MS)
  })

  it('tries a failed rotation again without focus or a request and returns to the normal schedule after a success', async () => {
    const clock = fakeClock()
    signIn(clock, 20)
    apiFake.on('POST /auth/refresh', networkError(), networkError(), freshTokens(clock))
    const rotated = vi.fn()
    window.addEventListener('fg:access_token_refreshed', rotated)

    startTokenAutoRefresh()
    await clock.advance(5_000)
    expect(apiFake.requests).toHaveLength(1)

    await clock.advance(PROACTIVE_RETRY_BASE_MS - 1)
    expect(apiFake.requests).toHaveLength(1)
    await clock.advance(1)
    expect(apiFake.requests).toHaveLength(2)

    await clock.advance(PROACTIVE_RETRY_BASE_MS * 2)
    expect(apiFake.requests).toHaveLength(3)
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-next')
    // Long-lived connections that carry the token hear the rotation once, from the success only.
    expect(rotated).toHaveBeenCalledTimes(1)
    window.removeEventListener('fg:access_token_refreshed', rotated)

    // Back on the normal schedule: the next rotation is 15 seconds before the new token expires, not after a retry wait.
    await clock.advance(44_000)
    expect(apiFake.requests).toHaveLength(3)
    await clock.advance(2_000)
    expect(apiFake.requests).toHaveLength(4)
  })

  it('stops after the most retries allowed and keeps the tokens', async () => {
    const clock = fakeClock()
    signIn(clock, 20)
    apiFake.on('POST /auth/refresh', networkError())

    startTokenAutoRefresh()
    await clock.advance(60 * 60_000)

    expect(apiFake.requests).toHaveLength(1 + PROACTIVE_RETRY_MAX)
    // A failure without a verdict never ends the session.
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-1')
  })

  it.each([
    [401, unauthorized()],
    [403, forbidden()],
  ])('does not try again a refresh rejected with %i and leaves the session to the login path', async (_status, reply) => {
    const clock = fakeClock()
    const location = locationFake()
    signIn(clock, 20)
    apiFake.on('POST /auth/refresh', reply)

    startTokenAutoRefresh()
    await clock.advance(10 * 60_000)

    expect(apiFake.requests).toHaveLength(1)
    expect(location.navigations).toEqual([])
  })

  it('rotates at once when the browser comes online after the retries ran out, and starts a new series', async () => {
    const clock = fakeClock()
    signIn(clock, 20)
    apiFake.on('POST /auth/refresh', networkError())
    startTokenAutoRefresh()
    await clock.advance(60 * 60_000)
    expect(apiFake.requests).toHaveLength(1 + PROACTIVE_RETRY_MAX)

    apiFake.on('POST /auth/refresh', freshTokens(clock))
    window.dispatchEvent(new Event('online'))
    await clock.advance(0)

    expect(apiFake.requests).toHaveLength(2 + PROACTIVE_RETRY_MAX)
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-next')
  })

  it('does nothing when it comes online with a healthy token, and joins a rotation already in flight', async () => {
    const clock = fakeClock()
    signIn(clock, 120)
    startTokenAutoRefresh()
    window.dispatchEvent(new Event('online'))
    await clock.advance(0)
    expect(apiFake.requests).toHaveLength(0)

    // The timer starts a rotation 15 seconds before the expiry and the server has not answered yet.
    const rotation = apiFake.hold()
    apiFake.on('POST /auth/refresh', rotation.reply)
    await clock.advance(105_000)
    expect(apiFake.requests).toHaveLength(1)
    // The token is now within that window, so coming online asks for a rotation: it joins the one in flight.
    window.dispatchEvent(new Event('online'))
    await clock.advance(0)
    expect(apiFake.requests).toHaveLength(1)

    rotation.release(freshTokens(clock)())
    await clock.advance(0)
    expect(apiFake.requests).toHaveLength(1)
  })

  it('stops the retries and the online listener on logout', async () => {
    const clock = fakeClock()
    signIn(clock, 20)
    apiFake.on('POST /auth/refresh', networkError())
    startTokenAutoRefresh()
    await clock.advance(5_000)
    expect(apiFake.requests).toHaveLength(1)

    stopTokenAutoRefresh()
    await clock.advance(60 * 60_000)
    window.dispatchEvent(new Event('online'))
    await clock.advance(0)

    expect(apiFake.requests).toHaveLength(1)
  })
})
