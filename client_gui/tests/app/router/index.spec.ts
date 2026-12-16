import { beforeEach, describe, expect, it, vi } from 'vitest'
import { signedIn } from '@testkit/network/signedIn'

// The real router (createWebHistory('/app') with the auth guard), loaded again for every case so it starts from the
// address the browser has at that moment, as it does on a page load.
async function freshRouter() {
  vi.resetModules()
  const module = await import('@/app/router/index')
  return module.default
}

describe('the /app router deep-link round trip', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/app/')
  })

  it('keeps an authenticated deep /app path and resolves its placeholder route', async () => {
    signedIn({ accessToken: 'token-deep-link' })
    const router = await freshRouter()

    // `push` resolves once the guards finished; installing the router on an app is not needed for that.
    await router.push('/projects?tab=x')

    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(window.location.pathname + window.location.search).toBe('/app/projects?tab=x')
    // Neither the dashboard at '/' nor the not-found catch-all.
    expect(router.currentRoute.value.name).toBe('projects')
  })

  it('keeps a nested deep path of a refresh-style direct navigation under its section', async () => {
    signedIn({ accessToken: 'token-deep-link' })
    window.history.replaceState({}, '', '/app/projects/nested/refresh')
    const router = await freshRouter()

    // What vue-router's own install does on a real page load: go to the address the browser already has.
    await router.push('/projects/nested/refresh')

    expect(router.currentRoute.value.fullPath).toBe('/projects/nested/refresh')
    expect(window.location.pathname).toBe('/app/projects/nested/refresh')
    // A path below a section stays in that section (the sidebar keeps it highlighted).
    expect(router.currentRoute.value.name).toBe('projects')
  })
})
