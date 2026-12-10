import { describe, expect, it } from 'vitest'
import { qaErrorOf } from '@/features/document'

// How a refused Q&A call is read for each server shape: the mutation policy envelope (423 GROUP_AI_RUN_LOCKED), the
// q routes' `{ ok: false, http_status, error_message }` (409 disposed, 403, 404, 400), 422 and no answer.

const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

describe('qaErrorOf — refusal shapes', () => {
  it.each([
    ['423 mutation policy envelope', axiosError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: '…', run_live: true } }), 'running', 423, 'GROUP_AI_RUN_LOCKED'],
    ['423 without code', axiosError(423, {}), 'running', 423, null],
    ['409 disposed (q route)', axiosError(409, { ok: false, http_status: 409, error_message: 'Modification not allowed: the group has been disposed.' }), 'disposed', 409, null],
    ['403 permission', axiosError(403, { ok: false, http_status: 403, error_message: 'Insufficient permissions' }), 'forbidden', 403, null],
    ['404 question gone', axiosError(404, { ok: false, http_status: 404, error_message: 'question_item 9 does not exist' }), 'not_found', 404, null],
    ['400 unknown option', axiosError(400, { ok: false, http_status: 400, error_message: 'unknown option id: o9' }), 'invalid', 400, null],
    ['422 validation', axiosError(422, { detail: [{ loc: ['body'], msg: 'body must not be empty' }] }), 'invalid', 422, null],
    ['500', axiosError(500, 'Internal Server Error'), 'other', 500, null],
    ['no answer', { isAxiosError: true, message: 'Network Error' }, 'network', null, null],
  ])('%s -> %s', (_label, error, kind, status, code) => {
    expect(qaErrorOf(error)).toEqual({ kind, status, code })
  })

  it('reads the status from the body when the transport has none', () => {
    expect(qaErrorOf({ response: { data: { ok: false, http_status: 403 } } }).kind).toBe('forbidden')
  })
})
