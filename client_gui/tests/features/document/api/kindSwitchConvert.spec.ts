import { describe, expect, it } from 'vitest'
import { kindSwitchConvert, toKindSwitchResult } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The R <-> B kind switch call: PATCH /api/v1/documents/{doc_id}/root-type sends the new type to the existing converter,
// and the answer gives the new identity (or the same row when the document already had the asked type).

const FLOW = 'flowgate.v02.0050'
const ROOT_R = `${FLOW}.0001-R`
const ROOT_B = `${FLOW}.0001-B`
const CONVERT = 'PATCH /api/v1/documents/:doc_id/root-type'

/** The converter's answer row (the documents row), shortened. */
const row = (docId: string, typeCode: string) => ({
  id: 77,
  doc_id: docId,
  project_id: 'flowgate',
  group_id: FLOW,
  type_code: typeCode,
  seq: 1,
  title: '새 요구사항',
  status: 'draft',
  doc_review_status: null,
  filename: `0001-${typeCode}_document.md`,
  updated_at: '2026-10-09T21:00:00+09:00',
})

describe('kindSwitchConvert', () => {
  it('sends the new type to the existing converter and reads the new identity', async () => {
    const route = apiFake.on(CONVERT, apiFake.ok({ data: row(ROOT_B, 'B') }))
    const result = await kindSwitchConvert(ROOT_R, 'B')
    expect(route.requests).toHaveLength(1)
    expect(route.requests[0]!.path).toBe(`/api/v1/documents/${encodeURIComponent(ROOT_R)}/root-type`)
    expect(route.requests[0]!.body).toEqual({ new_type: 'B' })
    expect(result.previousDocId).toBe(ROOT_R)
    expect(result.renamed).toBe(true)
    expect(result.document).toMatchObject({ docId: ROOT_B, typeCode: 'B', groupId: FLOW, projectId: 'flowgate', seq: 1, title: '새 요구사항' })
  })

  it('B -> R the same way', async () => {
    const route = apiFake.on(CONVERT, apiFake.ok({ data: row(ROOT_R, 'R') }))
    const result = await kindSwitchConvert(ROOT_B, 'R')
    expect(route.requests[0]!.path).toBe(`/api/v1/documents/${encodeURIComponent(ROOT_B)}/root-type`)
    expect(route.requests[0]!.body).toEqual({ new_type: 'R' })
    expect(result).toMatchObject({ previousDocId: ROOT_B, renamed: true, document: { docId: ROOT_R, typeCode: 'R' } })
  })

  it('a root that already had the asked type comes back as it is (not renamed)', () => {
    expect(toKindSwitchResult({ data: row(ROOT_R, 'R') }, ROOT_R)).toMatchObject({ renamed: false, document: { docId: ROOT_R } })
  })

  it('an answer without a document is an error, a transport error is thrown as it is', async () => {
    expect(() => toKindSwitchResult({ data: {} }, ROOT_R)).toThrow()
    apiFake.on(CONVERT, httpError(409, { error: 'flow_owned_by_graph' }))
    await expect(kindSwitchConvert(ROOT_R, 'B')).rejects.toMatchObject({ response: { status: 409, data: { error: 'flow_owned_by_graph' } } })
  })

  it('a succession answer carries its conversion', async () => {
    apiFake.on(CONVERT, apiFake.ok({
      data: row(ROOT_B, 'B'),
      conversion: { mode: 'succession', old_doc_id: ROOT_R, new_doc_id: ROOT_B, old_type: 'R', new_type: 'B', child_count: 3 },
    }))
    const result = await kindSwitchConvert(ROOT_R, 'B')
    expect(result.conversion).toEqual({ mode: 'succession', oldDocId: ROOT_R, newDocId: ROOT_B, childCount: 3 })
    expect(result.renamed).toBe(true)
  })

  it('a same-kind answer has no conversion', async () => {
    apiFake.on(CONVERT, apiFake.ok({ data: row(ROOT_R, 'R') }))
    expect((await kindSwitchConvert(ROOT_R, 'R')).conversion).toBeNull()
  })
})
