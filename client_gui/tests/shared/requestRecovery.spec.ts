import { describe, expect, it } from 'vitest'
import { effectScope, ref } from 'vue'
import { getRequest, postRequest } from '@shared/api'
import { notifyGetRetry, useRequestRecovery, type RetryNotice } from '@shared/requestRecovery'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { serviceUnavailable } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'

describe('retry presentation', () => {
  it('notifies the waiting panel on a real read retry but never replays a write', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const scope = effectScope()
    const loading = ref(true)
    const reconnecting = scope.run(() => useRequestRecovery(() => 'p:g', () => loading.value,
      (notice) => notice.path === '/api/v1/documents' && notice.groupId === 'g'))!
    apiFake.on('GET /api/v1/documents', serviceUnavailable(), apiFake.ok({}))
    apiFake.on('POST /api/v1/documents', serviceUnavailable())

    try {
      const read = getRequest('/api/v1/documents', { group_id: 'g' })
      await clock.advance(500)
      await read
      expect(apiFake.sequence()).toEqual(['GET /api/v1/documents', 'GET /api/v1/documents'])
      expect(reconnecting.value).toBe(true)
      loading.value = false
      expect(reconnecting.value).toBe(false)

      await expect(postRequest('/api/v1/documents', {})).rejects.toMatchObject({ code: 'ERR_BAD_RESPONSE', response: { status: 503 } })

      expect(apiFake.sequence()).toEqual(['GET /api/v1/documents', 'GET /api/v1/documents', 'POST /api/v1/documents'])
    } finally {
      scope.stop()
    }
    await restoreConnection(clock)
  })

  it('resets on scope changes and removes listeners on disposal', () => {
    const scope = effectScope()
    const key = ref('a')
    const reconnecting = scope.run(() => useRequestRecovery(() => key.value, () => true, () => true))!

    notifyGetRetry('/api/v1/documents')
    expect(reconnecting.value).toBe(true)
    key.value = 'b'
    expect(reconnecting.value).toBe(false)
    scope.stop()
    notifyGetRetry('/api/v1/documents')

    expect(reconnecting.value).toBe(false)
  })

  it('only publishes routing fields, without query secrets', () => {
    let notice: RetryNotice | undefined
    const listener = (event: Event) => { notice = (event as CustomEvent<RetryNotice>).detail }
    window.addEventListener('fg:get_retry', listener)
    try {
      notifyGetRetry('/api/v1/documents?token=secret-query', { group_id: 'g', token: 'private' })

      expect(notice?.path).toBe('/api/v1/documents')
      expect(notice?.groupId).toBe('g')
      expect(JSON.stringify(notice)).not.toContain('private')
      expect(JSON.stringify(notice)).not.toContain('secret-query')
    } finally {
      window.removeEventListener('fg:get_retry', listener)
    }
  })
})
