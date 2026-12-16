import { describe, expect, it } from 'vitest'
import { documentDownload, documentErrorOf, documentInfoRead, toDocumentInfo, toDocumentRecord } from '@/features/document'
import { getRetryDelayMs } from '@shared/api'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'

// The document upload and download reads: the buttons' document read keeps `download_available` (a boolean only)
// beside the record, which stays as other readers compare it. The download is the canonical Markdown download as a
// blob; a refusal, also a blob, is read back into its JSON envelope before it is thrown.

const ROW = { doc_id: 'flowgate.v02.0068.0007-T', title: '작업지시', type_code: 'T', is_editable: true, group_disposed: false }

// The shared GET retries a network failure once per delay of getRetryDelayMs; under fixedRandom the delays have no jitter.
const retryWait = (): number => [0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0)

describe('toDocumentInfo and documentInfoRead', () => {
  it('keeps download_available and is_editable when they are booleans', () => {
    expect(toDocumentInfo({ ...ROW, download_available: true })).toMatchObject({ isEditable: true, groupDisposed: false, downloadAvailable: true })
    expect(toDocumentInfo({ ...ROW, download_available: false }).downloadAvailable).toBe(false)
  })

  it('leaves it out when the server did not send a boolean (unknown keeps the button usable)', () => {
    for (const value of [undefined, null, 'true', 1]) {
      expect('downloadAvailable' in toDocumentInfo({ ...ROW, download_available: value })).toBe(false)
    }
  })

  it('the record of documentRead keeps its shape with no new field', () => {
    expect('downloadAvailable' in toDocumentRecord({ ...ROW, download_available: true })).toBe(false)
  })

  it('reads the same v0.1 document path as documentRead', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ ...ROW, download_available: true }))
    await expect(documentInfoRead('a b/c')).resolves.toMatchObject({ docId: ROW.doc_id, downloadAvailable: true })
    expect(route.requests[0]!.path).toBe('/api/v1/documents/a%20b%2Fc')
  })
})

describe('documentDownload', () => {
  it('GETs the canonical download as a blob and hands over the Content-Disposition', async () => {
    const blob = new Blob(['---\ntitle: x\n---\n# 본문\n'], { type: 'text/markdown' })
    const route = apiFake.on(
      'GET /api/v1/document/:doc_id/download',
      apiFake.ok(blob, 200, { 'content-disposition': 'attachment; filename="0007-T.md"' }),
    )
    const file = await documentDownload('flowgate.v02.0068.0007-T')
    expect(route.requests[0]!.path).toBe('/api/v1/document/flowgate.v02.0068.0007-T/download')
    expect(file.blob).toBe(blob)
    expect(file.disposition).toBe('attachment; filename="0007-T.md"')
  })

  it('no header gives a null disposition', async () => {
    apiFake.on('GET /api/v1/document/:doc_id/download', apiFake.ok(new Blob(['x']), 200, {}))
    expect((await documentDownload('d')).disposition).toBeNull()
  })

  it('a refusal arrives as a blob: it is read back into the envelope and thrown as it is', async () => {
    apiFake.on('GET /api/v1/document/:doc_id/download', httpError(404, { ok: false, http_status: 404, error_message: 'x' }))
    const refusal = await documentDownload('d').catch((thrown: unknown) => thrown)
    expect(refusal).toMatchObject({ response: { data: { http_status: 404 } } })
    expect(documentErrorOf(refusal)).toMatchObject({ kind: 'not_found', status: 404 })
  })

  it('a refusal body that is not JSON keeps the status readable', async () => {
    apiFake.on('GET /api/v1/document/:doc_id/download', { kind: 'response', status: 403, data: '<html>' })
    const refusal = await documentDownload('d').catch((thrown: unknown) => thrown)
    expect(refusal).toMatchObject({ response: { status: 403 } })
    expect(documentErrorOf(refusal).status).toBe(403)
  })

  it('a network failure is retried by the shared GET, then thrown as it is', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on('GET /api/v1/document/:doc_id/download', networkError())
    const failure = documentDownload('d').catch((thrown: unknown) => thrown)
    await clock.advance(retryWait())
    await settle()
    const thrown = await failure
    expect(thrown).toMatchObject({ isAxiosError: true })
    expect(documentErrorOf(thrown).kind).toBe('network')
  })
})
