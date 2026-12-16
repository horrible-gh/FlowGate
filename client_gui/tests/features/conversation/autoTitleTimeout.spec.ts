import { beforeEach, describe, expect, it } from 'vitest'
import api from '@shared/api'
import { DEFAULT_TIMEOUT_MS } from '@shared/apiTimeouts'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { autoTitleChat } from '@/features/conversation/api'

// The server allows one model answer up to this long (auto_title TIMEOUT_SEC).
const SERVER_MODEL_TIMEOUT_MS = 90_000
const CHAT = 'p.m.0001.0010-CH'

beforeEach(() => {
  signedIn()
})

describe('AI title request timeout', () => {
  it('outlasts the server model call', async () => {
    const clock = fakeClock()
    const answer = apiFake.hold()
    apiFake.on(`POST /api/v1/conversations/${CHAT}/auto-title`, answer.reply)
    const saved: { title?: string } = {}
    const request = autoTitleChat(CHAT, 'opus').then((chat) => { saved.title = chat.title })
    await settle()
    expect(apiFake.sequence()).toContain(`POST /api/v1/conversations/${CHAT}/auto-title`)
    // Still waiting after the server's whole model call: the 30s default would have given up long before.
    await clock.advance(SERVER_MODEL_TIMEOUT_MS)
    await settle()
    expect(saved.title).toBeUndefined()
    answer.release(apiFake.ok({ doc_id: CHAT, title: 'AI 제목' }))
    await request
    expect(saved.title).toBe('AI 제목')
    const sentTitle = apiFake.requests.find((r) => r.method === 'POST' && r.path === `/api/v1/conversations/${CHAT}/auto-title`)
    expect(sentTitle!.body).toEqual({ provider_id: 'opus' })
  })

  it('does not leak onto the chat creation next to it', async () => {
    const clock = fakeClock()
    apiFake.on('POST /api/v1/conversations', apiFake.hold().reply)
    const outcome = { state: 'pending' as 'pending' | 'answered' | 'failed' }
    void api.post('/api/v1/conversations', { project_id: 'p', group_id: 'p.m.0001', title: 'x' }).then(
      () => { outcome.state = 'answered' },
      () => { outcome.state = 'failed' },
    )
    await settle()
    await clock.advance(DEFAULT_TIMEOUT_MS - 1)
    await settle()
    expect(outcome.state).toBe('pending')
    await clock.advance(1)
    await settle()
    expect(outcome.state).toBe('failed')
  })
})
