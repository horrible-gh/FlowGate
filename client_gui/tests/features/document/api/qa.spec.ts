import { describe, expect, it } from 'vitest'
import { qaErrorOf, qaOpenItems } from '@/features/document/api/qa'
import { qnaAiFailureKey } from '@/features/qna/qnaModel'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'

// The Q&A document API: the complete open-question snapshot of a project, and how a refused call is classified.

const question = (seq: number) => ({ doc_id: `p.m.1.${String(seq).padStart(4, '0')}-T`, seq, title: 'Stored question', type_code: 'T' })

describe('qaOpenItems', () => {
  it('reads the complete snapshot of the project and returns its rows as they came', async () => {
    const items = [question(1), question(2)]
    const route = apiFake.on('GET /api/v1/q', apiFake.ok({ items, total: 99, badge_count: 999 }))

    await expect(qaOpenItems('p')).resolves.toEqual(items)

    expect(route.requests).toHaveLength(1)
    expect(route.requests[0]!.query).toEqual({ project_id: 'p' })
  })

  it('reads every readable project without a project id and keeps the names of each question', async () => {
    const items = [{ ...question(1), project_id: 'p', project_name: 'Alpha', flow_title: 'First Flow' }]
    const route = apiFake.on('GET /api/v1/q', apiFake.ok({ items }))

    await expect(qaOpenItems(null)).resolves.toEqual(items)
    await qaOpenItems(null, { background: true })

    expect(route.requests.map((request) => request.query)).toEqual([{}, {}])
  })

  it('propagates a snapshot failure instead of fabricating zero', async () => {
    apiFake.on('GET /api/v1/q', serverError())

    await expect(qaOpenItems('p')).rejects.toMatchObject({ response: { status: 500 } })
  })

  it('refuses an answer that carries no list of rows', async () => {
    apiFake.on('GET /api/v1/q', apiFake.ok({ total: 0 }))

    await expect(qaOpenItems('p')).rejects.toThrow('Invalid open-question snapshot')
  })
})

describe('qaErrorOf', () => {
  it.each([
    ['GROUP_AI_RUN_LOCKED', 423, 'running', 'ai_failure.running'],
    ['run_in_progress', 409, 'running', 'ai_failure.running'],
    ['no_enabled_provider', 409, 'no_provider', 'ai_failure.no_provider'],
    ['', 403, 'forbidden', 'ai_failure.forbidden'],
    ['', 404, 'not_found', 'ai_failure.not_found'],
    ['', 422, 'invalid', 'ai_failure.other'],
  ])('keeps the refusal classification of code "%s" with status %i', (code, status, kind, messageKey) => {
    const error = qaErrorOf({ response: { status, data: { code, http_status: status } } })

    expect(error).toEqual({ kind, status, code: code || null })
    expect(qnaAiFailureKey(error.kind)).toBe(messageKey)
  })

  it('reads the status from the body when the transport did not carry it', () => {
    expect(qaErrorOf({ response: { data: { http_status: 404 } } })).toMatchObject({ kind: 'not_found', status: 404 })
  })

  it('reads a code from the error envelope of the group mutation policy', () => {
    const error = qaErrorOf({ response: { status: 423, data: { error: { code: 'GROUP_AI_RUN_LOCKED' } } } })

    expect(error).toEqual({ kind: 'running', status: 423, code: 'GROUP_AI_RUN_LOCKED' })
  })

  it('tells a disposed group (409 without a code) from any other 409', () => {
    expect(qaErrorOf({ response: { status: 409, data: {} } }).kind).toBe('disposed')
    expect(qaErrorOf({ response: { status: 409, data: { error: { code: 'something_else' } } } }).kind).toBe('other')
  })

  it('classifies a failure without an answer as network and an unlisted status as other', () => {
    expect(qaErrorOf({ isAxiosError: true, message: 'Network Error' })).toEqual({ kind: 'network', status: null, code: null })
    expect(qaErrorOf({ response: { status: 500, data: {} } })).toMatchObject({ kind: 'other', status: 500 })
  })
})
