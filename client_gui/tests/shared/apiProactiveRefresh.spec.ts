import { afterEach, describe, expect, it } from 'vitest'
import { ensureValidAccessToken, startTokenAutoRefresh, stopTokenAutoRefresh } from '@shared/api'
import { clearDiagnostics, dumpDiagnostics } from '@shared/diagnostics/runtimeDiagnostics'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { expiringToken } from '@testkit/seed/shared/expiringToken'
import { fakeClock } from '@testkit/time/fakeClock'

// The access token lives only a short time, so a purely reactive refresh would show an expired-token answer on every
// expiry and leave live connections on a dead token. The client rotates the token a few seconds before it expires, and
// once up front when a page starts.

afterEach(() => {
  stopTokenAutoRefresh()
})

describe('proactive token refresh', () => {
  it('rotates the token shortly before it expires, without any refused request', async () => {
    const clock = fakeClock()
    signedIn({ accessToken: expiringToken(60, clock.now()), refreshToken: 'refresh-1' })
    // The rotated token expires 60 seconds after the moment the server answers, as the real server's does.
    apiFake.on('POST /auth/refresh', () => apiFake.ok({
      access_token: expiringToken(60, clock.now()),
      refresh_token: 'refresh-2',
    }))

    startTokenAutoRefresh()

    // The rotation is due 15 seconds before the expiry, so nothing is sent well before that.
    await clock.advance(30_000)
    expect(apiFake.requests).toHaveLength(0)

    await clock.advance(20_000)
    expect(apiFake.sequence()).toEqual(['POST /auth/refresh'])
    expect(apiFake.requests[0]!.body).toEqual({ refresh_token: 'refresh-1' })
    expect(sessionStorage.getItem('fg_refresh_token')).toBe('refresh-2')
  })

  it('rotates up front when the stored token has already expired', async () => {
    const clock = fakeClock()
    signedIn({ accessToken: expiringToken(-10, clock.now()), refreshToken: 'refresh-1' })
    const fresh = expiringToken(60, clock.now())
    apiFake.on('POST /auth/refresh', apiFake.ok({ access_token: fresh, refresh_token: 'refresh-2' }))

    const usable = await ensureValidAccessToken()

    expect(usable).toBe(true)
    expect(apiFake.sequence()).toEqual(['POST /auth/refresh'])
    expect(window.__accessToken__).toBe(fresh)
  })

  it('does not rotate a token that is still comfortably valid', async () => {
    const clock = fakeClock()
    signedIn({ accessToken: expiringToken(3_600, clock.now()), refreshToken: 'refresh-1' })

    const usable = await ensureValidAccessToken()

    expect(usable).toBe(true)
    expect(apiFake.requests).toHaveLength(0)
  })

  // A window focus while the page is already visible is not a return to the page; only a change of visibility is one.
  it('records a token recovery only for a visibility change, not for a focus in the same state', () => {
    const clock = fakeClock()
    signedIn({ accessToken: expiringToken(3_600, clock.now()), refreshToken: 'refresh-1' })
    startTokenAutoRefresh()
    const tokenRecoveries = () => dumpDiagnostics().entries
      .filter((entry) => entry.type === 'visibility_recovery' && entry.module === 'token').length

    clearDiagnostics()
    window.dispatchEvent(new Event('focus'))
    expect(tokenRecoveries()).toBe(0)

    document.dispatchEvent(new Event('visibilitychange'))
    expect(tokenRecoveries()).toBe(1)
  })
})
