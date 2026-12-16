import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { extractApiErrorMessage, localizeApiError, postRequest } from '@shared/api'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

describe('localizing the answer of a group locked by an AI run', () => {
  // The message of an error never comes from the raw detail text of the server: without a registered code the caller's
  // fallback is returned as it is.
  it('never returns the raw detail or message text and returns the fallback when no code is registered', () => {
    expect(extractApiErrorMessage(
      { response: { data: { detail: 'detail', error: { message: 'nested' } } } },
      'fallback',
    )).toBe('fallback')
    expect(extractApiErrorMessage(
      { response: { data: { error: { message: 'nested' } } } },
      'fallback',
    )).toBe('fallback')
    expect(extractApiErrorMessage(new Error('boom'), 'fallback')).toBe('fallback')
  })

  it('localizes both the legacy detail and the structured lease error', () => {
    i18n.global.locale.value = 'ko'
    const error = {
      response: {
        status: 423,
        data: {
          error: {
            code: 'GROUP_AI_RUN_LOCKED',
            message: 'server text',
            group_id: 'flowgate.default.0378',
            run_id: 'aiv_1',
          },
        },
      },
    } as any

    expect(localizeApiError(error)).toBe(error)
    const localized = '이 그룹에서 AI 실행이 진행 중입니다. 끝날 때까지 동작이 잠깁니다.'
    expect(error.response.data.detail).toBe(localized)
    expect(error.response.data.error.message).toBe(localized)
    expect(error.response.data.error.code).toBe('GROUP_AI_RUN_LOCKED')
    expect(error.response.data.error.run_id).toBe('aiv_1')
  })

  it('normalizes a locked answer that is not an object and leaves other statuses unchanged', () => {
    i18n.global.locale.value = 'en'
    const locked = { response: { status: 423, data: 'locked' } } as any
    localizeApiError(locked)
    const detail = 'An AI run is in progress for this group. Actions are locked until it finishes.'
    expect(locked.response.data).toEqual({
      detail,
      error: { code: 'GROUP_AI_RUN_LOCKED', message: detail },
    })

    const conflict = { response: { status: 409, data: { detail: 'conflict' } } } as any
    localizeApiError(conflict)
    expect(conflict.response.data.detail).toBe('conflict')
  })

  it('localizes a locked answer that reaches the caller through a request', async () => {
    i18n.global.locale.value = 'en'
    apiFake.on('POST /api/v1/work', httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', run_live: false } }))

    const error = await postRequest('/api/v1/work', {}).catch((failure) => failure)

    const orphaned = 'The previous run ended abnormally and left its lock behind. Click [Release Lock] to continue.'
    expect(error.response.status).toBe(423)
    expect(error.response.data.detail).toBe(orphaned)
    expect(error.response.data.error.message).toBe(orphaned)
    expect(apiFake.sequence()).toEqual(['POST /api/v1/work'])
  })
})
