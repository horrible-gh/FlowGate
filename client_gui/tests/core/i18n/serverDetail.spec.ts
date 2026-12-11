import { describe, expect, it } from 'vitest'
import { serverDetailOf } from '@/core/i18n/serverDetail'

// The server's own diagnostic of a failed request, kept apart from the app's localized general text.

const refusal = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

describe('the server diagnostic boundary', () => {
  it('keeps a server message, and drops a network failure, an empty body and the transport line', () => {
    expect(serverDetailOf(refusal(409, { ok: false, error: { code: 'project_exists', message: '이미 있는 프로젝트입니다.' } }))).toBe('이미 있는 프로젝트입니다.')
    expect(serverDetailOf({ isAxiosError: true, request: {}, message: 'Network Error' })).toBe('')
    expect(serverDetailOf(refusal(500, ''))).toBe('')
    const transport = Object.assign(new Error('Request failed with status code 502'), { isAxiosError: true, response: { status: 502, data: {} } })
    expect(serverDetailOf(transport)).toBe('')
  })

  // Told apart by where the text came from: a body message the Error repeats is kept.
  it('keeps a body message the Error repeats (Error.message == response message, message != code)', () => {
    const message = 'The group is archived; restore it before creating a chat.'
    const repeated = Object.assign(new Error(message), { isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'group_archived', message } } } })
    expect(serverDetailOf(repeated)).toBe(message)
    const codeOnly = Object.assign(new Error('group_archived'), { isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'group_archived', message: 'group_archived' } } } })
    expect(serverDetailOf(codeOnly)).toBe('')
  })
})
