import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import { fetchChatQuickMessages } from '@/features/conversation/quickMessages/api'

describe('fetchChatQuickMessages', () => {
  it('reads GET /projects/{id}/messages?usage=chat and keeps the row order', async () => {
    apiFake.on('GET /api/v1/projects/:id/messages', apiFake.ok({ data: [
      { id: 7, project_id: 'p 1', doc_type: '*', usage: 'chat', title: 'B', message: 'bee', kind: 'once', sort_order: 2 },
      { id: 3, project_id: 'p 1', doc_type: '*', usage: 'chat', title: 'A', message: 'ay', kind: 'sticky', sort_order: 1 },
    ] }))
    const list = await fetchChatQuickMessages('p 1')
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'GET', path: '/api/v1/projects/p%201/messages', query: { usage: 'chat' } })
    expect(list.map((i) => [i.id, i.kind])).toEqual([[3, 'sticky'], [7, 'once']])
  })

  it('rejects on a refused read (403) and on a malformed answer', async () => {
    apiFake.on('GET /api/v1/projects/:id/messages', forbidden(), apiFake.ok({}))
    await expect(fetchChatQuickMessages('p')).rejects.toThrow()
    await expect(fetchChatQuickMessages('p')).rejects.toThrow()
  })
})
