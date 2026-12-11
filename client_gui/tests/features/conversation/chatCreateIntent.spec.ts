import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { ConversationPanel } from '@/features/conversation'
import { HOLD_MAX_MS } from '@shared/connectionGate'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A lost create answer never makes a second chat. The panel sends one create intent (client_request_id) for every try of
// a draft, and the server answers with the chat an earlier try of that intent made. Two lost-answer orders are covered:
// the first create commits only after the GUI gave up, and the create commits while its answer is lost.

const PROJECT = 'flowgate'
const GROUP = 'flowgate.talk.0001'
const OTHER = 'flowgate.talk.0002'

type CreateMode = 'answer' | 'lost_then_commit_late' | 'commit_then_lose_answer'
interface ChatRow {
  doc_id: string
  title: string
  group_id: string
  type_code: 'CH'
  updated_at: string
  intent?: string
}
interface TurnRow {
  seq: number
  speaker: string
  body: string
  created_at: string
}

const bodyOf = (request: RecordedRequest): Record<string, unknown> => (request.body ?? {}) as Record<string, unknown>
const docOf = (request: RecordedRequest) => decodeURIComponent(request.path.split('/')[4] ?? '')

/** The server's conversation slice with the create intent contract of POST /conversations, served through apiFake. */
function createServer() {
  const server = {
    chats: [] as ChatRow[],
    turns: {} as Record<string, TurnRow[]>,
    /** How the next creates that no intent has answered yet go, in order; `answer` once the list is used up. */
    modes: [] as CreateMode[],
    /** Creates whose answer was lost before they were stored: committed by commitLate(). */
    running: [] as Array<() => void>,
    nextNo: 2,
    commitLate() {
      for (const commit of server.running.splice(0)) commit()
    },
  }
  const make = (body: Record<string, unknown>): ChatRow => {
    const docId = `${body.group_id}.00${String(server.nextNo++).padStart(2, '0')}-CH`
    const chat: ChatRow = {
      doc_id: docId,
      title: String(body.title),
      group_id: String(body.group_id),
      type_code: 'CH',
      updated_at: `2026-11-05T09:0${server.nextNo}:00Z`,
      intent: body.client_request_id as string | undefined,
    }
    server.chats.unshift(chat)
    server.turns[docId] = []
    return chat
  }

  // Registered first, so every route below wins over it; an unknown API path answers like the server does.
  apiFake.on('* /api/v1/*', httpError(404, { ok: false, error: { code: 'no_route' } }))
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  apiFake.on('GET /api/v1/documents', (request) =>
    apiFake.ok(server.chats.filter((c) => c.group_id === request.query.group_id).map(({ intent: _intent, ...c }) => c)))
  apiFake.on('GET /api/v1/documents/:docId/conversation/turns', (request) => {
    const all = server.turns[docOf(request)] ?? []
    return apiFake.ok({ turns: all, participants: [], me: null, head_seq: all.at(-1)?.seq ?? 0, next_after_seq: null, prev_before_seq: null })
  })
  apiFake.on('POST /api/v1/documents/:docId/conversation/read', (request) =>
    apiFake.ok({ me: { participant_key: 'u', last_read_seq: bodyOf(request).last_read_seq } }))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [], default_provider_id: null }))
  apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({ settings: { send_action: 'none' }, domain: {} }))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
  apiFake.on('GET /api/v1/chat-activity/:docId', (request) =>
    apiFake.ok({ ok: true, doc_id: request.path.split('/').pop(), commands: [], changes: [] }))
  apiFake.on('POST /api/v1/conversations', (request) => {
    const body = bodyOf(request)
    // The intent contract: a try of this intent that already made its chat gets that chat back.
    const made = body.client_request_id
      ? server.chats.find((c) => c.intent === body.client_request_id && c.group_id === body.group_id)
      : undefined
    if (made) {
      return apiFake.ok({ ok: true, doc_id: made.doc_id, title: made.title, type_code: 'CH', status: 'approved', updated_at: made.updated_at, replayed: true })
    }
    const mode = server.modes.shift() ?? 'answer'
    if (mode === 'lost_then_commit_late') {
      server.running.push(() => void make(body))
      return networkError()
    }
    const chat = make(body)
    if (mode === 'commit_then_lose_answer') return networkError()
    return apiFake.ok({ ok: true, doc_id: chat.doc_id, title: chat.title, type_code: 'CH', status: 'approved', updated_at: chat.updated_at })
  })
  apiFake.on('POST /api/v1/documents/:docId/conversation/turn', (request) => {
    const list = (server.turns[docOf(request)] ??= [])
    const turn = { seq: list.length + 1, speaker: 'user', body: String(bodyOf(request).body), created_at: '2026-11-05T09:10:00Z' }
    list.push(turn)
    return apiFake.ok({ turn, head_seq: turn.seq })
  })
  return server
}

let clock!: FakeClock
let wrapper!: VueWrapper

beforeEach(() => {
  clock = fakeClock()
})

async function mountPanel(groupId = GROUP): Promise<void> {
  const mounted = await mountApp(ConversationPanel, { props: { projectId: PROJECT, groupId } })
  wrapper = mounted.wrapper
  await settle()
}

const find = (id: string) => wrapper.find(`[data-test="${id}"]`)
const findAll = (id: string) => wrapper.findAll(`[data-test="${id}"]`)
const requestsTo = (method: string, path: string) => apiFake.requests.filter((r) => r.method === method && r.path === path)
const creates = () => requestsTo('POST', '/api/v1/conversations')
const intentOf = (request: RecordedRequest) => bodyOf(request).client_request_id

async function submit(text: string) {
  await find('conv-input').setValue(text)
  await find('conv-composer').trigger('submit')
  await settle()
}

/**
 * A lost answer starts the shared client's connection probe, and GETs wait for it. The probe's first try is due within
 * HOLD_MAX_MS; advancing the fake clock past that lets it answer, so the waiting GETs go out.
 */
async function connectionReturns() {
  await clock.advance(HOLD_MAX_MS)
  await settle()
}

describe('a lost create answer never makes a second chat', () => {
  it('timeout, empty list re-read, the first create committing late, then a retry: one chat and the first message stored once', async () => {
    const server = createServer()
    server.modes.push('lost_then_commit_late')
    await mountPanel()

    await submit('첫 메시지')
    expect(find('conv-notice').exists()).toBe(true) // the try failed on screen
    await connectionReturns()
    // the list read after the timeout: the server has not stored the chat yet
    expect(server.chats).toHaveLength(0)
    expect(requestsTo('GET', '/api/v1/documents').length).toBeGreaterThanOrEqual(2)

    server.commitLate() // the first create commits only after the GUI gave up
    expect(server.chats.map((c) => c.doc_id)).toEqual([`${GROUP}.0002-CH`])

    await submit('첫 메시지') // the user tries again from the same draft
    const [first, retry] = creates()
    expect(intentOf(first)).toMatch(/^chat-/)
    expect(intentOf(retry)).toBe(intentOf(first))
    expect(server.chats.map((c) => c.doc_id)).toEqual([`${GROUP}.0002-CH`]) // no second chat
    expect(server.turns[`${GROUP}.0002-CH`].map((t) => t.body)).toEqual(['첫 메시지']) // stored once
    expect(findAll('tl-message').map((m) => m.find('.tl-text').text())).toEqual(['첫 메시지'])
    expect(find('conv-notice').exists()).toBe(false)
  })

  it('the create committing with its answer lost, then a retry: one chat, the first message once, and one chat after a reload', async () => {
    const server = createServer()
    server.modes.push('commit_then_lose_answer')
    await mountPanel()

    await submit('첫 메시지')
    await connectionReturns()
    expect(server.chats).toHaveLength(1)
    expect(server.turns[`${GROUP}.0002-CH`]).toEqual([]) // the message was not sent to a chat the GUI did not get

    await submit('첫 메시지')
    expect(creates()).toHaveLength(2)
    expect(intentOf(creates()[1])).toBe(intentOf(creates()[0]))
    expect(server.chats).toHaveLength(1)
    expect(server.turns[`${GROUP}.0002-CH`].map((t) => t.body)).toEqual(['첫 메시지'])

    // reload (F5): the list shows that one chat with its one message
    wrapper.unmount()
    await mountPanel()
    expect(server.chats).toHaveLength(1)
    expect(findAll('tl-message').map((m) => m.find('.tl-text').text())).toEqual(['첫 메시지'])
  })

  it('another draft or another Flow gets another create intent, and a made chat ends its intent', async () => {
    const server = createServer()
    server.modes.push('commit_then_lose_answer')
    await mountPanel()
    await submit('첫 메시지')
    await connectionReturns()
    const lost = intentOf(creates()[0])

    await find('conv-new-btn').trigger('click') // [+]: a new draft is a new intent
    await settle()
    await submit('다른 대화')
    expect(intentOf(creates()[1])).not.toBe(lost)
    expect(server.chats).toHaveLength(2)

    await find('conv-new-btn').trigger('click')
    await settle()
    await submit('세 번째') // the previous intent made its chat: not reused
    expect(new Set(creates().map(intentOf)).size).toBe(3)

    await wrapper.setProps({ groupId: OTHER })
    await settle()
    await submit('다른 플로우')
    expect(new Set(creates().map(intentOf)).size).toBe(4)
    expect(server.chats.filter((c) => c.group_id === OTHER)).toHaveLength(1)
  })
})
