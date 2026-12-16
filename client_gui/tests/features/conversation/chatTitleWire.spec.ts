import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { autoTitleChat, fetchChats } from '@/features/conversation/api'

const A = 'p.m.0001.0002-CH'
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }

beforeEach(() => {
  signedIn()
})

describe('title metadata and strict success wire', () => {
  it.each(['owed', 'claimed', 'done', 'manual', 'failed'])('preserves %s from JSON and object meta', async (state) => {
    const meta = { chat_auto_title: { state, title: 'New chat' } }
    for (const wire of [meta, JSON.stringify(meta)]) {
      apiFake.on('GET /api/v1/documents', apiFake.ok([{ doc_id: A, title: 'New chat', meta: wire }]))
      expect((await fetchChats(SCOPE))[0].autoTitle).toEqual({ state, provisionalTitle: 'New chat' })
    }
  })

  it.each([null, undefined, '', '{', [], 0, { chat_auto_title: [] }, { chat_auto_title: { state: 'future', title: 'New chat' } }, { chat_auto_title: { state: 'owed' } }])('never infers owed from malformed or missing meta %j', async (meta) => {
    apiFake.on('GET /api/v1/documents', apiFake.ok([{ doc_id: A, title: 'New chat', meta }]))
    expect((await fetchChats(SCOPE))[0].autoTitle ?? null).toBeNull()
  })

  it.each([{}, { doc_id: 'other', title: 'valid' }, { doc_id: A }, { doc_id: A, title: '' }, { doc_id: A, title: '  ' }])('rejects malformed success %j', async (data) => {
    apiFake.on(`POST /api/v1/conversations/${A}/auto-title`, apiFake.ok(data))
    await expect(autoTitleChat(A, 'local')).rejects.toMatchObject({ status: null })
  })

  it('uses the response id and title without inventing response metadata', async () => {
    apiFake.on(`POST /api/v1/conversations/${A}/auto-title`, apiFake.ok({ doc_id: A, title: 'Stored title' }))
    expect(await autoTitleChat(A, 'local')).toEqual({ id: A, title: 'Stored title', updatedAt: null })
  })
})
