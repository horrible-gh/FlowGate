import { describe, expect, it } from 'vitest'
import { ConversationRequestError, renameChat } from '@/features/conversation/api'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'

const CHAT_ID = 'p.m.0001.0003-CH'

describe('failures of the Conversation requests', () => {
  it('a Conversation failure carries only the server words, so the notice is not followed by an English line', async () => {
    const clock = fakeClock()
    apiFake.on(
      'PATCH /api/v1/documents/:id',
      networkError(),
      httpError(403, { ok: false, error: { code: 'forbidden', message: '권한이 없습니다.' } }),
    )

    const silent = await renameChat(CHAT_ID, '새 제목').catch((error: unknown) => error)
    expect(silent).toBeInstanceOf(ConversationRequestError)
    expect((silent as Error).message).toBe('')
    const said = await renameChat(CHAT_ID, '새 제목').catch((error: unknown) => error)
    expect(said).toBeInstanceOf(ConversationRequestError)
    expect((said as ConversationRequestError).message).toBe('권한이 없습니다.')
    expect((said as ConversationRequestError).code).toBe('forbidden')

    expect(apiFake.requests.map((request) => [request.method, request.path, request.body])).toEqual([
      ['PATCH', `/api/v1/documents/${CHAT_ID}`, { title: '새 제목' }],
      ['PATCH', `/api/v1/documents/${CHAT_ID}`, { title: '새 제목' }],
    ])
    // The dropped connection started the recovery; let it finish so the next test starts connected.
    await restoreConnection(clock)
  })
})
