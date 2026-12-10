import { describe, expect, it } from 'vitest'
import * as documentApi from '@/features/document'
import { documentContentRead, documentErrorOf } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, notFound } from '@testkit/network/httpErrors'

// The document body read: GET /api/v1/documents/content?doc_id=. A file that is not written yet reads as an empty
// body, so the document opens empty; other failures are thrown as they are. The client sends no whole-body save.

const DOC = 'flowgate.v02.0053.0007-TR'

describe('documentContentRead', () => {
  it('reads the stored file as it is, frontmatter included', async () => {
    const route = apiFake.on('GET /api/v1/documents/content', apiFake.ok({ content: '---\ntitle: x\n---\n# 본문\n' }))
    await expect(documentContentRead(DOC)).resolves.toEqual({
      docId: DOC,
      content: '---\ntitle: x\n---\n# 본문\n',
      missing: false,
    })
    expect(route.requests[0]!.path).toBe('/api/v1/documents/content')
    expect(route.requests[0]!.query).toEqual({ doc_id: DOC })
  })

  it('a file that is not written yet (404) is an empty body, so the document opens empty', async () => {
    apiFake.on('GET /api/v1/documents/content', notFound('x'))
    await expect(documentContentRead(DOC)).resolves.toEqual({ docId: DOC, content: '', missing: true })
  })

  it('other read failures are thrown as they are', async () => {
    apiFake.on('GET /api/v1/documents/content', forbidden('x'))
    const error = await documentContentRead(DOC).catch((thrown: unknown) => thrown)
    expect(documentErrorOf(error).kind).toBe('forbidden')
  })

  it('no whole-body save is exposed or sent; the card document session revise is the only save', () => {
    const save = apiFake.on('PATCH /api/v1/documents/content', apiFake.ok({}))
    expect('documentContentSave' in documentApi).toBe(false)
    expect(typeof documentApi.cardDocumentRevise).toBe('function')
    expect(save.requests).toHaveLength(0)
  })
})
