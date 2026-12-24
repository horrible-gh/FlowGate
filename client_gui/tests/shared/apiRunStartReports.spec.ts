import { describe, expect, it } from 'vitest'
import { flushPendingRunStartReports, reportRunStart } from '@shared/api'
import { readRunStartReports, type RunStartReport } from '@shared/runStartReports'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError, unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'

// A run start that met trouble is reported to the server log through a bare transport that never refreshes the session,
// redirects or retries. A report the server has not taken waits in this browser.

const REPORT_ROUTE = 'POST /api/v1/client-reports/run-start-trouble'
const X = '12345678-1234-4567-89ab-000000000001'
const signInAsAlice = () => signedIn({ accessToken: `x.${btoa(JSON.stringify({ sub: 'alice' }))}.x` })
const report = (id: string, extra: Partial<RunStartReport> = {}): RunStartReport => ({
  id, projectId: 'p', flowId: 'f', commandRequestId: X, mode: 'step', stage: 'start', outcome: 'recovered', status: null,
  code: null, misses: 2, elapsedMs: 1234.6, occurredAt: '2026-11-19T00:00:00.000Z', requestId: null, ...extra,
})

describe('run start reports on the api transport', () => {
  it('sends the fixed fields and keeps nothing once the server has taken them', async () => {
    signInAsAlice()
    const reports = apiFake.on(REPORT_ROUTE, apiFake.ok({ ok: true }))
    await reportRunStart(report('report-0001'))
    expect(reports.requests.map((request) => request.body)).toEqual([{
      id: 'report-0001', project_id: 'p', flow_id: 'f', command_request_id: X, mode: 'step', stage: 'start',
      outcome: 'recovered', status: null, code: null, misses: 2, elapsed_ms: 1235,
      occurred_at: '2026-11-19T00:00:00.000Z', request_id: null,
    }])
    expect(readRunStartReports('alice')).toEqual([])
  })

  it.each([
    ['no answer', () => networkError()],
    ['503', () => httpError(503, {})],
    ['401', () => unauthorized()],
  ] as const)('a report met by %s waits, and the next flush sends it', async (_name, refuse) => {
    signInAsAlice()
    apiFake.on(REPORT_ROUTE, refuse())
    await reportRunStart(report('report-0001'))
    // No token refresh and no retry: the refused report was the only request.
    expect(apiFake.sequence()).toEqual([REPORT_ROUTE])
    expect(readRunStartReports('alice').map((row) => row.id)).toEqual(['report-0001'])
    const reports = apiFake.on(REPORT_ROUTE, apiFake.ok({ ok: true }))
    await flushPendingRunStartReports()
    expect(reports.requests).toHaveLength(1)
    expect(readRunStartReports('alice')).toEqual([])
  })

  it('a report the full browser storage refuses is still sent, now or at the next flush', async () => {
    signInAsAlice()
    localStorage.setItem('full', 'x'.repeat(4_999_000))
    apiFake.on(REPORT_ROUTE, networkError())
    for (const n of [1, 2, 3, 4, 5]) await reportRunStart(report(`report-000${n}`))
    expect(localStorage.getItem('flowgate.user.alice.run-start-reports')?.length ?? 0).toBeLessThan(1_000)
    const reports = apiFake.on(REPORT_ROUTE, apiFake.ok({ ok: true }))
    await flushPendingRunStartReports()
    expect(reports.requests.map((request) => (request.body as { id: string }).id)).toEqual([1, 2, 3, 4, 5].map((n) => `report-000${n}`))
    expect(readRunStartReports('alice')).toEqual([])
  })

  it.each([404, 422])('a report refused with HTTP %i is dropped and does not hold back the next one', async (status) => {
    signInAsAlice()
    apiFake.on(REPORT_ROUTE, (request) => ((request.body as { id: string }).id === 'report-0001' ? httpError(status, {}) : apiFake.ok({ ok: true })))
    await reportRunStart(report('report-0001'))
    await reportRunStart(report('report-0002'))
    expect(apiFake.sequence()).toEqual([REPORT_ROUTE, REPORT_ROUTE])
    expect(readRunStartReports('alice')).toEqual([])
  })
})
