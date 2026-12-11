import { describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter, isNavigationFailure, NavigationFailureType } from 'vue-router'
import { installAuthGuard } from '@/core/router/guard'
import { locationFake } from '@testkit/browser/locationFake'
import { signedIn } from '@testkit/network/signedIn'

// A real router with the guard installed: a blocked navigation shows up as an aborted push.
function guardedRouter() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:pathMatch(.*)*', component: { render: () => null } }],
  })
  installAuthGuard(router)
  return router
}

describe('installAuthGuard', () => {
  it('allows navigation when an in-memory access token is present', async () => {
    const address = locationFake('http://localhost/app/projects?tab=x')
    signedIn({ accessToken: 'token-1' })
    // Leave only the in-memory copy of the token; the next case covers the stored one.
    sessionStorage.removeItem('fg_access_token')

    const result = await guardedRouter().push('/projects')

    expect(result).toBeUndefined()
    expect(address.navigations).toEqual([])
  })

  it('recovers the token from sessionStorage', async () => {
    const address = locationFake('http://localhost/app/projects?tab=x')
    sessionStorage.setItem('fg_access_token', 'token-2')

    const result = await guardedRouter().push('/projects')

    expect(result).toBeUndefined()
    expect(address.navigations).toEqual([])
  })

  it('blocks navigation and redirects to /login with the current /app path as next', async () => {
    const address = locationFake('http://localhost/app/projects?tab=x')

    const result = await guardedRouter().push('/projects')

    expect(isNavigationFailure(result, NavigationFailureType.aborted)).toBe(true)
    expect(address.navigations).toEqual([
      { kind: 'href', url: `http://localhost/login?next=${encodeURIComponent('/app/projects?tab=x')}` },
    ])
  })
})
