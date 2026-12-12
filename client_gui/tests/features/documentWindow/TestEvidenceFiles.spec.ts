import { describe, expect, it } from 'vitest'
import TestEvidenceFiles from '@/features/documentWindow/TestEvidenceFiles.vue'
import { getRetryDelayMs } from '@shared/api'
import { fakeClock } from '@testkit/time/fakeClock'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const EVIDENCE = '/api/v1/documents/ts/test-spec/evidence'
const CASE_EVIDENCE = '/api/v1/documents/ts/test-spec/cases/TC-001/evidence'

const file = (key: string, kind: string, attempt: number) => ({ key, filename: `${key}.txt`, download_url: `/download/${key}`, preview_url: `/preview/${key}`, test_evidence: { kind, attempt } })
const listing = () => ({
  attachments: [file('old', 'output', 1), file('current', 'output', 2), file('input', 'input', 2)],
  cases: { 'TC-001': { attempt: 2, pass_reason: null } },
})

const mountEvidence = () => mountApp(TestEvidenceFiles, { props: { tsId: 'ts', caseId: 'TC-001' }, locale: 'en' })

describe('case evidence files', () => {
  it('separates kinds and previous attempts, previews text, emits eligibility', async () => {
    apiFake.on(`GET ${EVIDENCE}`, apiFake.ok(listing()))
    apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence/:key/preview', apiFake.ok({ kind: 'text', text: 'observed' }))
    const { wrapper } = await mountEvidence()
    await settle(3)
    const output = wrapper.get('[data-test="case-evidence-output"]')
    expect(output.get('details').text()).toContain('old.txt')
    expect(output.get('details').attributes('open')).toBeUndefined()
    expect(output.text()).toContain('current.txt')
    expect(output.text()).not.toContain('input.txt')
    expect(output.findAll('pre').map((p) => p.text())).toEqual(['observed', 'observed'])
    expect(wrapper.emitted('eligibility')?.at(-1)).toEqual([null])
    wrapper.unmount()
  })

  it('uploads every dropped file with the server attempt and selected kind', async () => {
    apiFake.on(`GET ${EVIDENCE}`, apiFake.ok(listing()))
    apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence/:key/preview', apiFake.ok({ kind: 'text', text: 'observed' }))
    const write = apiFake.on(`POST ${CASE_EVIDENCE}`, apiFake.ok({}))
    const { wrapper } = await mountEvidence()
    await settle(3)
    await wrapper.get('[data-test="case-evidence-log"]').trigger('drop', { dataTransfer: { files: [new File(['a'], 'a.log'), new File(['b'], 'b.log')] } })
    await waitUntil(() => wrapper.emitted('uploaded') !== undefined)
    expect(write.requests).toHaveLength(2)
    for (const request of write.requests) {
      expect(request.path).toBe(CASE_EVIDENCE)
      expect(request.body).toMatchObject({ kind: 'log', attempt: '2' })
    }
    expect(wrapper.emitted('uploaded')).toHaveLength(1)
    wrapper.unmount()
  })

  it('fails closed after a read error and prevents uploading', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on(`GET ${EVIDENCE}`, networkError())
    const { wrapper } = await mountEvidence()
    await clock.advance([0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0))
    await waitUntil(() => wrapper.find('[role="alert"]').exists())
    // the alert names the failed operation; the error text itself is the shared api's, not a fixed word
    expect(wrapper.get('[role="alert"]').text()).toContain('File operation failed')
    expect(wrapper.emitted('eligibility')?.at(-1)).toEqual(['evidence_unavailable'])
    expect(wrapper.findAll('input').every((input) => input.attributes('disabled') !== undefined)).toBe(true)
    wrapper.unmount()
    await restoreConnection(clock)
  })
})
