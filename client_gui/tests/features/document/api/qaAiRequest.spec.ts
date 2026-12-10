import { describe, expect, it } from 'vitest'
import { qaErrorOf, qaRequestAiAnswer, toQaAiRequestResult } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'

// Asking an AI to answer one question: POST /api/v1/q/{doc_id}/items/{id}/answers/ai-request. Its admission refusals
// keep the ai-invoke envelope (a flat `code` beside `http_status`), which qaErrorOf reads next to the q routes' own.

const DOC = 'flowgate.v02.0060.0009-T'

/** The ai-request admission refusal as the route answers it: the ai-invoke envelope beside the q fields. */
const admission = (status: number, code: string) => ({
  isAxiosError: true,
  response: { status, data: { ok: false, http_status: status, error_message: 'm', help_url: 'h', doc_id: DOC, item_id: 31, code, message: 'm' } },
})
const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

describe('qaRequestAiAnswer', () => {
  it('asks an AI to answer the question with an empty body (the project provider chain)', async () => {
    const route = apiFake.on(
      'POST /api/v1/q/:doc_id/items/:item/answers/ai-request',
      apiFake.ok({ ok: true, doc_id: DOC, item_id: 31, run_id: 'aiv_9', status: 'running', provider: 'claude' }),
    )
    await expect(qaRequestAiAnswer(DOC, 31)).resolves.toEqual({ docId: DOC, itemId: 31, runId: 'aiv_9', status: 'running' })
    expect(route.requests[0]!.path).toBe(`/api/v1/q/${encodeURIComponent(DOC)}/items/31/answers/ai-request`)
    expect(route.requests[0]!.body).toEqual({})
  })

  it('normalizes a thin answer', () => {
    expect(toQaAiRequestResult({ ok: true })).toEqual({ docId: null, itemId: null, runId: null, status: null })
  })
})

describe('qaErrorOf — the ai-request admission refusals', () => {
  it.each([
    ['409 run_in_progress', admission(409, 'run_in_progress'), 'running', 409, 'run_in_progress'],
    ['409 run_still_live', admission(409, 'run_still_live'), 'running', 409, 'run_still_live'],
    ['409 no_enabled_provider', admission(409, 'no_enabled_provider'), 'no_provider', 409, 'no_enabled_provider'],
    ['409 no_provider_registered', admission(409, 'no_provider_registered'), 'no_provider', 409, 'no_provider_registered'],
    ['409 provider_unavailable', admission(409, 'provider_unavailable'), 'no_provider', 409, 'provider_unavailable'],
    ['409 another admission code', admission(409, 'worktree_unavailable'), 'other', 409, 'worktree_unavailable'],
    ['409 disposed (q route, no code)', axiosError(409, { ok: false, http_status: 409, error_message: 'Modification not allowed: the group has been disposed.' }), 'disposed', 409, null],
    ['404 question gone', axiosError(404, { ok: false, http_status: 404, error_message: 'question_item 9 does not belong' }), 'not_found', 404, null],
    ['403', axiosError(403, { ok: false, http_status: 403, error_message: 'perm_document_create required' }), 'forbidden', 403, null],
    ['500 ai_dispatch_failed', admission(500, 'ai_dispatch_failed'), 'other', 500, 'ai_dispatch_failed'],
    ['423 mutation policy', axiosError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm' } }), 'running', 423, 'GROUP_AI_RUN_LOCKED'],
  ])('%s -> %s', (_label, error, kind, status, code) => {
    expect(qaErrorOf(error)).toEqual({ kind, status, code })
  })
})
