import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useSystemStartup } from '@/features/settings/components/systemStartup'
import { SettingSaveError } from '@/features/settings/systemRuntimeApi'
import { apiFake } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { STARTUP_ROUTE, STARTUP_VIEW, grantSystem, signInDelegated, signOutDelegated } from '@testkit/seed/features/settings/components/startupFixtures'

// The start-time values are read once for every System screen. A failed read is reported with a retry instead of the
// lines silently missing, and it no longer throws away what was read before.

beforeEach(signInDelegated)
afterEach(signOutDelegated)

describe('the shared start-time view', () => {
  it('a failed read keeps the error and the view read before; the retry reads again', async () => {
    const startup = useSystemStartup()
    apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
    await startup.ensure()
    expect(startup.item('port')?.value).toBe('8000')

    apiFake.on(STARTUP_ROUTE, serverError())
    await startup.ensure(true)
    expect(startup.status.value).toBe('error')
    expect(startup.error.value).toBeInstanceOf(SettingSaveError)
    expect(startup.item('port')?.value).toBe('8000')

    apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
    await startup.ensure(true)
    expect(startup.status.value).toBe('ready')
    expect(startup.error.value).toBeNull()
  })

  it('an older server without the API (404) is not an error to retry', async () => {
    const startup = useSystemStartup()
    const read = apiFake.on(STARTUP_ROUTE, notFound())
    await startup.ensure()
    expect(startup.status.value).toBe('unsupported')
    await startup.ensure()
    expect(read.requests).toHaveLength(1)
  })

  it('a read-only account never reads them', async () => {
    grantSystem(['system.settings.read'])
    const read = apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
    await useSystemStartup().ensure()
    expect(read.requests).toHaveLength(0)
  })
})
