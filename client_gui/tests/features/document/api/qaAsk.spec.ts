import { describe, expect, it } from 'vitest'
import { qaAsk, toQaAskResult } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// Registering a question as the signed-in person: POST /api/v1/q/{doc_id}/questions, answered with the added ids.

const DOC = 'flowgate.v02.0060.0009-T'

describe('qaAsk', () => {
  it('registers one question as a person and returns the added ids', async () => {
    const route = apiFake.on('POST /api/v1/q/:doc_id/questions', apiFake.ok({ ok: true, doc_id: DOC, added_item_ids: [31] }))
    await expect(qaAsk({ docId: DOC, body: '완료 기준은 무엇인가요?' })).resolves.toEqual({ docId: DOC, itemIds: [31] })
    expect(route.requests).toHaveLength(1)
    expect(route.requests[0]!.path).toBe(`/api/v1/q/${encodeURIComponent(DOC)}/questions`)
    expect(route.requests[0]!.body).toEqual({ asker_kind: 'human', questions: [{ body: '완료 기준은 무엇인가요?' }] })
  })

  it('reads only integer ids', () => {
    expect(toQaAskResult({ ok: true, doc_id: DOC, added_item_ids: [3, 'x', 4.5, null, 5] })).toEqual({ docId: DOC, itemIds: [3, 5] })
    expect(toQaAskResult(null)).toEqual({ docId: null, itemIds: [] })
  })

  it('a refusal is thrown as it is', async () => {
    apiFake.on('POST /api/v1/q/:doc_id/questions', httpError(409, { ok: false, http_status: 409, error_message: 'Modification not allowed: the group has been disposed.' }))
    await expect(qaAsk({ docId: DOC, body: 'q' })).rejects.toMatchObject({ response: { status: 409, data: { http_status: 409 } } })
  })
})
