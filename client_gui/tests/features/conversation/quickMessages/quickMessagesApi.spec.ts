import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import { fetchChatQuickMessages } from '@/features/conversation/quickMessages/api'

describe('fetchChatQuickMessages', () => {
  it('reads GET /me/quick-messages and keeps the row order', async () => {
    apiFake.on('GET /api/v1/me/quick-messages', apiFake.ok({ data: [
      { id: 7, title: 'B', message: 'bee', kind: 'once', sort_order: 2 },
      { id: 3, title: 'A', message: 'ay', kind: 'sticky', sort_order: 1 },
    ] }))
    const list = await fetchChatQuickMessages()
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'GET', path: '/api/v1/me/quick-messages' })
    expect(list.map((i) => [i.id, i.kind])).toEqual([[3, 'sticky'], [7, 'once']])
  })

  it('rejects on a refused read (403) and on a malformed answer', async () => {
    apiFake.on('GET /api/v1/me/quick-messages', forbidden(), apiFake.ok({}))
    await expect(fetchChatQuickMessages()).rejects.toThrow()
    await expect(fetchChatQuickMessages()).rejects.toThrow()
  })
})
