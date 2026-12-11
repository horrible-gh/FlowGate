import { describe, expect, it } from 'vitest'
import api, { flushPendingTreeReports } from '@shared/api'
import { readTreeReports } from '@shared/treeReadReports'
import { apiFake } from '@testkit/network/apiFake'
import { unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

// The tree reads (full tree and designer tree of a project) leave a small failure report that is sent after the next
// success, through a bare transport that never refreshes the session, redirects or retries.

const REPORT_ROUTE = 'POST /api/v1/client-reports/tree-read-failed'
// The reads set their own limit so that the failure does not wait for the long ceiling of the tree paths.
const READ_LIMIT_MS = 2_000

const signInAsAlice = () => signedIn({ accessToken: `x.${btoa(JSON.stringify({ sub: 'alice' }))}.x` })

describe('tree failure reports on the api transport', () => {
  it.each([
    ['/api/v1/projects/p/groups/tree?token=secret-value', '/api/v1/projects/p/groups/tree', 'full_tree'],
    ['/api/v1/projects/p/git/groups/g/tree', '/api/v1/projects/p/git/groups/g/tree', 'designer_tree'],
  ])('observes failure and later success for %s', async (path, route, treeScreen) => {
    const clock = fakeClock()
    signInAsAlice()
    const reports = apiFake.on(REPORT_ROUTE, apiFake.ok({ ok: true }))
    apiFake.on(`GET ${route}`, apiFake.hold().reply)

    const failed = api.get(path, { timeout: READ_LIMIT_MS, _getRetryCount: 99 } as never).catch((error: unknown) => error)
    await clock.advance(READ_LIMIT_MS)

    expect(await failed).toMatchObject({ code: 'ECONNABORTED' })
    expect(readTreeReports('alice')).toHaveLength(1)
    expect(readTreeReports('alice')[0]).toMatchObject({ project_id: 'p', screen: treeScreen, status: 'no_response' })
    expect(JSON.stringify(readTreeReports('alice'))).not.toContain('secret')
    expect(reports.requests).toHaveLength(0)

    // The timeout marked the connection lost; the later read must be the one that finds it back, not one held in the
    // connection gate until the recovery probe answers.
    await restoreConnection(clock)
    apiFake.on(`GET ${route}`, apiFake.ok({}))
    await api.get(path)
    await waitUntil(() => expect(readTreeReports('alice')).toHaveLength(0))

    expect(reports.requests).toHaveLength(1)
    expect(reports.requests[0]).toMatchObject({ body: { project_id: 'p', screen: treeScreen, status: 'no_response' } })
    expect(JSON.stringify(reports.requests[0]!.body)).not.toContain('secret')
  })

  it('startup flush uses silent transport and retains a refused report', async () => {
    signInAsAlice()
    const reports = apiFake.on(REPORT_ROUTE, unauthorized())
    localStorage.setItem('flowgate.user.alice.tree-read-failures', JSON.stringify([{
      id: 'tree-12345678', project_id: 'p', screen: 'full_tree', status: 504, elapsed_ms: 1,
      occurred_at: new Date().toISOString(), request_id: 'request-1',
    }]))

    await flushPendingTreeReports()

    expect(reports.requests).toHaveLength(1)
    // No token refresh, no retry: the refused report was the only request.
    expect(apiFake.sequence()).toEqual([REPORT_ROUTE])
    expect(readTreeReports('alice')).toHaveLength(1)
    expect(window.__accessToken__).toBeDefined()
  })
})
