import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { settle } from '@testkit/time/settle'
import {
  ConversationRequestError,
  createChat,
  fetchChats,
  fetchTurns,
  markRead,
  postTurn,
  renameChat,
} from '@/features/conversation/api'

const SCOPE = { projectId: 'flowgate', groupId: 'flowgate.v02.0031' }
const CHAT = 'p.m.0001.0002-CH'

const sent = (method: string, path: string): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === method && request.path === path)
const lastSent = (method: string, path: string): RecordedRequest => {
  const list = sent(method, path)
  return list[list.length - 1]!
}

beforeEach(() => {
  signedIn()
})

describe('chat list / title / new chat', () => {
  it('lists the CH documents of the Flow, newest first', async () => {
    apiFake.on('GET /api/v1/documents', apiFake.ok([
      { doc_id: 'flowgate.v02.0031.0003-CH', title: 'Old', updated_at: '2026-10-04T00:00:00Z' },
      { doc_id: 'flowgate.v02.0031.0005-CH', title: '', updated_at: '2026-10-06T00:00:00Z' },
    ]))
    const chats = await fetchChats(SCOPE)
    expect(lastSent('GET', '/api/v1/documents').query).toEqual({
      project_id: 'flowgate',
      group_id: 'flowgate.v02.0031',
      type_code: 'CH',
      limit: '200',
    })
    expect(chats).toEqual([
      { id: 'flowgate.v02.0031.0005-CH', title: 'flowgate.v02.0031.0005-CH', updatedAt: '2026-10-06T00:00:00Z' },
      { id: 'flowgate.v02.0031.0003-CH', title: 'Old', updatedAt: '2026-10-04T00:00:00Z' },
    ])
  })

  it('renames through PATCH /documents/{id}', async () => {
    apiFake.on('PATCH /api/v1/documents/p.m.0001.0002-CH', apiFake.ok({ doc_id: 'p.m.0001.0002-CH', title: 'New name', updated_at: 'x' }))
    const saved = await renameChat('p.m.0001.0002-CH', 'New name')
    expect(lastSent('PATCH', '/api/v1/documents/p.m.0001.0002-CH').body).toEqual({ title: 'New name' })
    expect(saved.title).toBe('New name')
  })

  // a standalone CH through POST /conversations — no
  // member-document lookup, no prev_doc_id, no module, no next-empty.
  it('creates a standalone chat through POST /conversations with the scope and the title only', async () => {
    apiFake.on('POST /api/v1/conversations', apiFake.ok({
      ok: true,
      doc_id: 'flowgate.v02.0031.0007-CH',
      project_id: 'flowgate',
      group_id: 'flowgate.v02.0031',
      type_code: 'CH',
      title: '새 대화',
      status: 'approved',
      created_at: '2026-10-06T02:00:00Z',
      updated_at: '2026-10-06T02:00:01Z',
    }))
    const created = await createChat(SCOPE, '새 대화')
    expect(apiFake.requests.filter((request) => request.method === 'GET')).toEqual([])
    expect(sent('POST', '/api/v1/conversations')).toHaveLength(1)
    expect(lastSent('POST', '/api/v1/conversations').body).toEqual({ project_id: 'flowgate', group_id: 'flowgate.v02.0031', title: '새 대화' })
    expect(created).toEqual({ id: 'flowgate.v02.0031.0007-CH', title: '새 대화', updatedAt: '2026-10-06T02:00:01Z' })
  })

  it('surfaces a refusal with its HTTP status and the envelope code', async () => {
    apiFake.on('POST /api/v1/conversations', httpError(409, {
      ok: false,
      error: { code: 'conversation_number_reservation_failed', message: 'retry' },
    }))
    await expect(createChat(SCOPE, 'x')).rejects.toMatchObject({ status: 409, code: 'conversation_number_reservation_failed' })
  })

  it('refuses an answer without a document id', async () => {
    apiFake.on('POST /api/v1/conversations', apiFake.ok({ ok: true }))
    await expect(createChat(SCOPE, 'x')).rejects.toBeInstanceOf(ConversationRequestError)
  })
})

describe('turns', () => {
  it('reads a page with the same query names as the v0.1 ConversationView', async () => {
    apiFake.on(`GET /api/v1/documents/${CHAT}/conversation/turns`, apiFake.ok({
      turns: [{ seq: 4, speaker: 'ai', participant_key: 'ai:opus', display_name: 'Opus', body: 'hi', created_at: 'T', stale_since_seq: 3 }],
      participants: [{ participant_key: 'u:test', kind: 'user', display_name: 'test', last_read_seq: 4 }],
      me: { participant_key: 'u:test', last_read_seq: 4 },
      head_seq: 4,
      next_after_seq: null,
      prev_before_seq: 1,
    }))
    const page = await fetchTurns(CHAT, { includeHead: true, limit: 50 })
    expect(lastSent('GET', `/api/v1/documents/${CHAT}/conversation/turns`).query).toEqual({ include_head: '1', limit: '50' })
    expect(page).toEqual({
      turns: [{ seq: 4, messageVersion: 1, deletedAt: null, speaker: 'ai', participantKey: 'ai:opus', displayName: 'Opus', body: 'hi', sourceRunId: null, basedOnSeq: null, staleSinceSeq: 3, createdAt: 'T' }],
      participants: [{ key: 'u:test', kind: 'user', displayName: 'test', lastReadSeq: 4 }],
      myReadSeq: 4,
      myParticipantKey: 'u:test',
      headSeq: 4,
      nextAfterSeq: null,
      prevBeforeSeq: 1,
    })
    apiFake.on('GET /api/v1/documents/c/conversation/turns', apiFake.ok({
      turns: [], participants: [], me: null, head_seq: 7, next_after_seq: null, prev_before_seq: null,
    }))
    await fetchTurns('c', { afterSeq: 7, limit: 50 })
    expect(lastSent('GET', '/api/v1/documents/c/conversation/turns').query).toEqual({ after_seq: '7', limit: '50' })
    await fetchTurns('c', { beforeSeq: 3, limit: 30 })
    expect(lastSent('GET', '/api/v1/documents/c/conversation/turns').query).toEqual({ before_seq: '3', limit: '30' })
  })

  it('posts a turn with its idempotency key and reports read positions', async () => {
    apiFake.on('POST /api/v1/documents/c/conversation/turn', apiFake.ok({ turn: { seq: 9, speaker: 'user', body: 'x' }, head_seq: 9 }))
    const res = await postTurn('c', { body: 'x', idempotencyKey: 'sess_1', basedOnSeq: 8 })
    expect(lastSent('POST', '/api/v1/documents/c/conversation/turn').body).toEqual({ body: 'x', idempotency_key: 'sess_1', based_on_seq: 8 })
    expect(res.turn?.seq).toBe(9)
    expect(res.headSeq).toBe(9)
    apiFake.on('POST /api/v1/documents/c/conversation/read', apiFake.ok({ me: { participant_key: 'u', last_read_seq: 9 } }))
    expect(await markRead('c', 9)).toBe(9)
    expect(lastSent('POST', '/api/v1/documents/c/conversation/read').body).toEqual({ last_read_seq: 9, reason: 'viewed' })
  })

  it('keeps the HTTP status of a failure', async () => {
    apiFake.on('POST /api/v1/documents/c/conversation/turn', httpError(422, { detail: 'bad' }))
    const error = await postTurn('c', { body: 'x', idempotencyKey: 'k', basedOnSeq: 0 }).catch((e) => e)
    expect(error).toBeInstanceOf(ConversationRequestError)
    expect(error.status).toBe(422)
    await settle()
  })
})
