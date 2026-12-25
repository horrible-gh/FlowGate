// An in-memory FlowGate server for the conversation panel's own HTTP source, answered through apiFake.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { servePanelBaseline } from '@testkit/seed/features/conversation/recoveryPanel'

export const HTTP_PROJECT = 'proj'
export const HTTP_GROUP = 'proj.m.0001'
export const HTTP_CHAT = `${HTTP_GROUP}.0011-CH`

export interface ServerTurn {
  source_run_id?: string | null
  seq: number
  speaker: string
  body: string
  created_at: string
}

/** What the server holds; a test changes it while the panel runs and the next read answers it. */
export interface HttpServer {
  chats: Array<Record<string, unknown>>
  turns: Record<string, ServerTurn[]>
  commands: Array<Record<string, unknown>>
  changes: Array<Record<string, unknown>>
  run: null | { id: string; status: 'running' | 'finished' }
}

const refusal = (status: number, code: string): Reply => httpError(status, { ok: false, error: { code, message: code } })
const chatOf = (request: RecordedRequest, at: number): string => decodeURIComponent(request.path.split('/')[at] ?? '')
const bodyOf = (request: RecordedRequest): Record<string, unknown> => (request.body ?? {}) as Record<string, unknown>

/** Registers the server's routes: one chat with one user turn, no run, no command. Reads the panel makes that are not listed answer 404. */
export function serveHttpPanel(): HttpServer {
  const owedTitles = new Map<string, string>()
  let nextChatNo = 12
  const server: HttpServer = {
    chats: [{ doc_id: HTTP_CHAT, title: '빌드 확인', type_code: 'CH', updated_at: '2026-10-06T08:00:00Z' }],
    turns: { [HTTP_CHAT]: [{ seq: 1, speaker: 'user', body: '빌드 돌려 줘', created_at: '2026-10-06T08:01:00Z' }] },
    commands: [],
    changes: [],
    run: null,
  }
  // Later routes win: the catch-all first, then the panel baseline, the general run route and the specific ones.
  apiFake.on('GET /api/v1/*', notFound())
  servePanelBaseline()
  const runDetail = (runId: string) => {
    const base = { run_id: runId, action_scope: 'chat', group_id: HTTP_GROUP }
    // The live detail omits doc_ref and the terminal fields.
    return server.run?.status === 'running' ? { ...base, status: 'running' }
      : { ...base, doc_ref: HTTP_CHAT, status: 'finished', end_reason: 'exited', outcome: 'complete', exit_code: 0 }
  }
  apiFake.on('GET /api/v1/ai-invoke/:run', (request): Reply => apiFake.ok(runDetail(chatOf(request, 4))))
  apiFake.on('GET /api/v1/ai-invoke/runs/details', (request): Reply => apiFake.ok({ ok: true,
    items: new URL(request.url).searchParams.getAll('run_id').map((runId) => ({ run_id: runId, status: 200, body: runDetail(runId) })) }))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'opus', name: 'Opus' }], default_provider_id: 'opus' }))
  apiFake.on('GET /api/v1/ai-invoke/active', () => apiFake.ok(server.run?.status === 'running'
    ? { active: true, run_id: server.run.id, status: 'running', doc_ref: HTTP_CHAT } : { active: false }))
  apiFake.on('GET /api/v1/ai-invoke/runs', () => apiFake.ok({
    items: server.run ? [{ run_id: server.run.id, doc_ref: HTTP_CHAT }] : [], total: server.run ? 1 : 0, has_more: false,
  }))
  apiFake.on('POST /api/v1/ai-invoke/start', () => {
    server.run = { id: 'run-1', status: 'running' }
    return apiFake.ok({ run_id: 'run-1' })
  })
  apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({ settings: { send_action: 'none' }, domain: {} }))
  apiFake.on('GET /api/v1/documents/:id/conversation/settings', apiFake.ok({ settings: {} }))
  apiFake.on('GET /api/v1/documents', () => apiFake.ok(server.chats))
  apiFake.on('GET /api/v1/documents/:id/conversation/turns', (request) => {
    const all = server.turns[chatOf(request, 4)] ?? []
    const after = request.query.after_seq
    const list = after != null ? all.filter((turn) => turn.seq > Number(after)) : all
    return apiFake.ok({ turns: list, participants: [], me: null, head_seq: all.at(-1)?.seq ?? 0, next_after_seq: null, prev_before_seq: null })
  })
  apiFake.on('POST /api/v1/documents/:id/conversation/read', (request) => apiFake.ok({ me: { participant_key: 'u', last_read_seq: bodyOf(request).last_read_seq } }))
  apiFake.on('POST /api/v1/documents/:id/conversation/turn', (request) => {
    const list = (server.turns[chatOf(request, 4)] ??= [])
    const turn = { seq: list.length + 1, speaker: 'user', body: String(bodyOf(request).body), created_at: '2026-10-06T09:01:00Z' }
    list.push(turn)
    return apiFake.ok({ turn, head_seq: turn.seq })
  })
  apiFake.on('GET /api/v1/chat-activity/:id', (request) => {
    const doc = chatOf(request, 4)
    return apiFake.ok({
      ok: true,
      doc_id: doc,
      commands: server.commands.filter((command) => command.doc_id === doc && (!request.query.run_id || command.ai_run_id === request.query.run_id)),
      changes: server.changes.filter((change) => change.doc_id === doc),
    })
  })
  apiFake.on('GET /api/v1/chat-activity/:id/runs/:run/diff', (request) => apiFake.ok({
    ok: true,
    data: {
      run_id: 'run-1',
      path: request.query.path,
      status: 'M',
      old: { exists: true, binary: false, truncated: false, size: 9, content: 'x\nbuild: 1\n' },
      new: { exists: true, binary: false, truncated: false, size: 9, content: 'x\nbuild: 2\n' },
    },
  }))
  apiFake.on('POST /api/v1/chat-commands/:id/decision', (request) => {
    const command = server.commands.find((entry) => entry.request_id === chatOf(request, 4))
    if (!command) return refusal(404, 'chat_command_not_found')
    if (command.status !== 'pending_approval') return refusal(409, 'chat_command_already_decided')
    Object.assign(command, bodyOf(request).decision === 'approve' ? { status: 'approved' } : { status: 'rejected', rejected_by: 'user' })
    return apiFake.ok({ ok: true, request: { ...command } })
  })
  apiFake.on('POST /api/v1/conversations', (request) => {
    const body = bodyOf(request)
    const docId = `${HTTP_GROUP}.00${nextChatNo++}-CH`
    const created = { doc_id: docId, title: body.title, type_code: 'CH', updated_at: '2026-10-06T09:00:00Z' }
    if (body.auto_title === true) owedTitles.set(docId, String(body.title))
    server.chats.unshift(created)
    server.turns[docId] = []
    return apiFake.ok({ ok: true, ...created, project_id: body.project_id, group_id: body.group_id, status: 'approved', created_at: created.updated_at })
  })
  // The one AI title of a chat created owing it, while its provisional title stands.
  apiFake.on('POST /api/v1/conversations/:id/auto-title', (request) => {
    const chat = server.chats.find((entry) => entry.doc_id === chatOf(request, 4))
    if (!chat) return refusal(404, 'conversation_not_found')
    const provisional = owedTitles.get(String(chat.doc_id))
    owedTitles.delete(String(chat.doc_id))
    if (provisional === undefined) return refusal(409, 'conversation_auto_title_not_owed')
    if (chat.title !== provisional) return refusal(409, 'conversation_title_changed')
    chat.title = '빌드 실패 원인'
    return apiFake.ok({ ok: true, doc_id: chat.doc_id, title: chat.title, updated_at: '2026-10-06T09:02:00Z' })
  })
  return server
}
