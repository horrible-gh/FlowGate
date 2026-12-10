import { describe, expect, it } from 'vitest'
import { qaAnswer, toQaAnswerResult } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// Answering a question as the signed-in person: POST /api/v1/q/{doc_id}/items/{item_id}/answers.

const DOC = 'test2.default.0017.0002-N'

describe('qaAnswer', () => {
  it('posts a human answer with the prose and the picked option', async () => {
    const route = apiFake.on(
      'POST /api/v1/q/:doc_id/items/:item/answers',
      apiFake.ok({ ok: true, doc_id: DOC, item_id: 10, answer_id: 21, author_kind: 'human', status: 'pending' }),
    )
    const result = await qaAnswer({ docId: DOC, itemId: 10, body: '코드 품질 위주로', selectedOptionIds: ['o1'] })
    expect(route.requests[0]!.path).toBe(`/api/v1/q/${encodeURIComponent(DOC)}/items/10/answers`)
    expect(route.requests[0]!.body).toEqual({ body: '코드 품질 위주로', author_kind: 'human', selected_option_ids: ['o1'] })
    expect(result).toEqual({ docId: DOC, itemId: 10, answerId: 21, authorKind: 'human', status: 'pending' })
  })

  it('a pick alone is sent with an empty body (the server fills the label)', async () => {
    const route = apiFake.on(
      'POST /api/v1/q/:doc_id/items/:item/answers',
      apiFake.ok({ ok: true, doc_id: DOC, item_id: 10, answer_id: 22, author_kind: 'human', status: 'done' }),
    )
    await qaAnswer({ docId: DOC, itemId: 10, body: '', selectedOptionIds: ['o2'] })
    expect(route.requests[0]!.body).toEqual({ body: '', author_kind: 'human', selected_option_ids: ['o2'] })
  })

  it('normalizes a partial answer response', () => {
    expect(toQaAnswerResult({ ok: true })).toEqual({ docId: null, itemId: null, answerId: null, authorKind: null, status: null })
  })

  it('a refusal is thrown as it is', async () => {
    apiFake.on(
      'POST /api/v1/q/:doc_id/items/:item/answers',
      httpError(409, { ok: false, http_status: 409, error_message: 'Modification not allowed: the group has been disposed.' }),
    )
    await expect(qaAnswer({ docId: DOC, itemId: 10, body: 'x', selectedOptionIds: [] })).rejects.toMatchObject({
      response: { status: 409, data: { http_status: 409 } },
    })
  })
})
