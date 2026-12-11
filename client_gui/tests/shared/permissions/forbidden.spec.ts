import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { getRequest, postRequest } from '@shared/api'
import { dismissForbidden, isQuietForbiddenPath, onForbidden, useForbidden } from '@shared/permissions/forbidden'
import { onCapabilitiesInvalidated } from '@shared/permissions/capabilities'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, unauthorized } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'

// The common refusal handling lives in the response interceptor of shared/api.ts: a 403 raises the "no permission" box
// (shared/permissions/forbidden) once for every caller, a quiet probe or a call that words its own refusal does not,
// and a 401 still ends at the sign-in page. Only the network is replaced; the interceptor is the real one.

beforeEach(() => {
  dismissForbidden()
})
afterEach(() => {
  dismissForbidden()
})

describe('a 403 raises the common no permission box', () => {
  it('raises the box for a refused read with the path without the query and the reason of the server', async () => {
    apiFake.on('GET /api/v1/projects/:id/groups', forbidden('project_access_denied'))
    await expect(getRequest('/api/v1/projects/p2/groups', { limit: 5 })).rejects.toMatchObject({ response: { status: 403 } })
    const { event } = useForbidden()
    expect(event.value?.path).toBe('/api/v1/projects/p2/groups')
    expect(event.value?.detail).toBe('project_access_denied')
  })

  it('raises it for a refused write too so that a button with no words of its own is never silent', async () => {
    apiFake.on('POST /api/v1/documents', httpError(403, { detail: { code: 'role_limit' } }))
    await expect(postRequest('/api/v1/documents', { a: 1 })).rejects.toMatchObject({ response: { status: 403 } })
    expect(useForbidden().event.value?.detail).toBe('role_limit')
    expect(apiFake.requests[0]).toMatchObject({ method: 'POST', path: '/api/v1/documents', body: { a: 1 } })
  })

  it('still gives the caller the error so that it can word its own refusal', async () => {
    apiFake.on('GET /api/v1/x', forbidden('x'))
    await expect(getRequest('/api/v1/x')).rejects.toMatchObject({ response: { status: 403 } })
  })

  it('does not raise the box for a call that words its own refusal but the listeners still hear it', async () => {
    apiFake.on('GET /api/v1/x', forbidden('x'))
    const heard = vi.fn()
    const off = onForbidden(heard)
    await expect(getRequest('/api/v1/x', {}, { fgSuppressForbidden: true } as never)).rejects.toMatchObject({ response: { status: 403 } })
    expect(useForbidden().event.value).toBeNull()
    expect(heard).toHaveBeenCalledTimes(1)
    off()
  })

  it('never raises the box for the quiet probes: permission reads, sign-in, the self-check line and the chat image check', async () => {
    apiFake.on('GET /*', forbidden('x'))
    for (const path of ['/api/v1/projects/p1/capabilities', '/rbac/projects/p1/my-permissions', '/auth/login', '/api/v1/flows/f1/nodes/n1/self-check', '/api/v1/flows/f1/images/i1/content']) {
      await expect(getRequest(path)).rejects.toMatchObject({ response: { status: 403 } })
    }
    expect(apiFake.requests).toHaveLength(5)
    expect(useForbidden().event.value).toBeNull()
    expect(isQuietForbiddenPath('/api/v1/documents/x')).toBe(false)
    expect(isQuietForbiddenPath('/flowgate/api/v1/projects/p1/capabilities?x=1')).toBe(true)
  })

  it('makes the screen ask for its permissions again once per burst and not once per refusal', async () => {
    // The start lies past the gap left by the refusals the earlier tests of this file caused.
    const clock = fakeClock(Date.now() + 60_000)
    apiFake.on('GET /*', forbidden())
    const heard = vi.fn()
    const off = onCapabilitiesInvalidated(heard)
    for (let i = 0; i < 3; i += 1) await expect(getRequest(`/api/v1/x${i}`)).rejects.toMatchObject({ response: { status: 403 } })
    expect(heard).toHaveBeenCalledTimes(1)
    await clock.advance(10_000)
    await expect(getRequest('/api/v1/later')).rejects.toMatchObject({ response: { status: 403 } })
    expect(heard).toHaveBeenCalledTimes(2)
    off()
  })

  it('never raises it for other errors such as 404, 409 and 422', async () => {
    for (const status of [404, 409, 422]) {
      apiFake.on('POST /api/v1/x', httpError(status, {}))
      await expect(postRequest('/api/v1/x', {})).rejects.toMatchObject({ response: { status } })
    }
    expect(apiFake.requests).toHaveLength(3)
    expect(useForbidden().event.value).toBeNull()
  })

  it('closes the box on dismiss', async () => {
    apiFake.on('GET /api/v1/x', forbidden('x'))
    await expect(getRequest('/api/v1/x')).rejects.toMatchObject({ response: { status: 403 } })
    expect(useForbidden().event.value).not.toBeNull()
    useForbidden().dismiss()
    expect(useForbidden().event.value).toBeNull()
  })
})

describe('a 401 for a turned-off account or an ended session goes to the sign-in page and not to the no permission box', () => {
  it.each(['User account is inactive', 'session_revoked'])('ends at /login without the box when the server says %s and no refresh token is left', async (detail) => {
    const location = locationFake('http://localhost/app/designer')
    apiFake.on('GET /api/v1/projects', unauthorized(detail))
    await expect(getRequest('/api/v1/projects')).rejects.toMatchObject({ code: 'ERR_NO_REFRESH_TOKEN' })
    expect(location.navigations).toEqual([{ kind: 'href', url: `http://localhost/login?next=${encodeURIComponent('/app/designer')}` }])
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects'])
    expect(useForbidden().event.value).toBeNull()
  })
})
