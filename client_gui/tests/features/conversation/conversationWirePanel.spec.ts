import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { ConversationPanel } from '@/features/conversation'
import { mountApp } from '@testkit/mount/mountApp'
import { servePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
type Lang = 'ko' | 'en' | 'ja'

interface Raw {
  turns: Array<Record<string, unknown>>
  runs: Array<Record<string, unknown>>
  commands: Array<Record<string, unknown>>
}

let raw: Raw
let getFailure = false
let wrapper: VueWrapper | null = null

function fixture(): Raw {
  return {
    turns: [{ seq: 1, speaker: 'user', body: 'isolated input', source_run_id: null },
      { seq: 2, speaker: 'ai', body: 'isolated partial reply', source_run_id: 'partial' }],
    runs: [
      { run_id: 'partial', status: 'finished', doc_ref: A, group_id: 'p.m.0001', end_reason: 'timeout', outcome: 'none', exit_code: null },
      { run_id: 'empty', status: 'finished', doc_ref: A, group_id: 'p.m.0001', end_reason: 'all_providers_failed', outcome: 'none', exit_code: null,
        fallback_history: [{ detail: 'isolated provider failure', remote_final: { cause: 'workdir_missing', message: 'isolated path missing', workdir: '/isolated/job' } }] },
      { run_id: 'stop', status: 'finished', doc_ref: A, group_id: 'p.m.0001', end_reason: 'cancelled', outcome: 'none', exit_code: null },
    ],
    commands: [{ request_id: 'fixture-command', ai_run_id: 'partial', command: 'isolated fixture command', status: 'succeeded', exit_code: 0,
      anchor_seq: 2, anchor_position: 'before', anchor_state: 'reply' }],
  }
}

const isLive = (status: unknown) => ['running', 'cancelling', 'pause_requested'].includes(String(status))

function installRoutes() {
  servePanelRoutes()
  apiFake.on('GET /api/v1/documents', apiFake.ok([{ doc_id: A, title: 'isolated chat' }, { doc_id: B, title: 'other chat' }]))
  apiFake.on(`GET /api/v1/documents/${A}/conversation/turns`, (request) => {
    if (getFailure && request.query.after_seq !== undefined) return httpError(500, { detail: 'isolated read unavailable' })
    const after = request.query.after_seq === undefined ? null : Number(request.query.after_seq)
    const turns = raw.turns.filter((t) => after === null || Number(t.seq) > after)
    return apiFake.ok({ turns, head_seq: 2, next_after_seq: null, prev_before_seq: null })
  })
  apiFake.on(`GET /api/v1/documents/${B}/conversation/turns`, apiFake.ok({ turns: [], head_seq: 0, next_after_seq: null, prev_before_seq: null }))
  apiFake.on('GET /api/v1/documents/:doc/conversation/settings', apiFake.ok({ settings: { context_checkpoint_seq: null, context_checkpoint_kind: null } }))
  apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({ settings: {}, source_access_scope: { project_id: 'p', group_id: 'p.m.0001' } }))
  apiFake.on('POST /api/v1/documents/*', apiFake.ok({}))
  apiFake.on('GET /api/v1/chat-activity/*', (request) => apiFake.ok({ commands: request.path.endsWith(A) ? raw.commands : [], changes: [] }))
  // Registered before the exact routes below, so those win for their own paths (a later reply for a route wins).
  const runDetail = (runId: string): { status: number; body: unknown } => {
    const run = raw.runs.find((r) => String(r.run_id) === runId)
    if (!run) return { status: 404, body: { detail: 'not found' } }
    // A running detail has no doc_ref; it does carry `provider` and the applied `source_access`.
    return { status: 200, body: isLive(run.status)
      ? { run_id: run.run_id, status: run.status, action_scope: 'chat', group_id: run.group_id,
          provider: (run as { provider?: unknown }).provider ?? null, source_access: (run as { source_access?: unknown }).source_access ?? null }
      : run }
  }
  apiFake.on('GET /api/v1/ai-invoke/*', (request) => {
    const { status, body } = runDetail(request.path.split('/').at(-1)!)
    return status === 200 ? apiFake.ok(body) : httpError(status, body)
  })
  apiFake.on('GET /api/v1/ai-invoke/runs/details', (request) => apiFake.ok({ ok: true,
    items: new URL(request.url).searchParams.getAll('run_id').map((runId) => ({ run_id: runId, ...runDetail(runId) })) }))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'fixture', name: 'isolated provider' }] }))
  apiFake.on('POST /api/v1/ai-invoke/*', apiFake.ok({}))
  apiFake.on('GET /api/v1/ai-invoke/active', () => {
    const active = raw.runs.find((run) => isLive(run.status))
    return apiFake.ok(active ? { active: true, run_id: active.run_id, doc_ref: active.doc_ref, status: active.status } : { active: false })
  })
  apiFake.on('GET /api/v1/ai-invoke/runs', () => apiFake.ok({
    items: raw.runs.map(({ run_id, doc_ref }) => ({ run_id, doc_ref })), total: raw.runs.length, has_more: false,
  }))
}

async function open(lang: Lang = 'ko'): Promise<void> {
  wrapper = (await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001' }, locale: lang })).wrapper
  await settle(2)
}

const statuses = () => wrapper!.findAll('[data-test="tl-status"]').map((w) => w.text())
const requestsOf = (method: string): RecordedRequest[] => apiFake.requests.filter((request) => request.method === method)

describe('isolated server wire through the panel', () => {
  it.each(['ko', 'en', 'ja'] as const)('renders body+timeout and all restored reasons in %s after a page reload', async (lang) => {
    raw = fixture()
    signedIn()
    installRoutes()
    const before = JSON.stringify(raw)
    await open(lang)
    expect(wrapper!.text()).toContain('isolated partial reply')
    const failed = String(i18n.global.t('gui.conversation.status.run_failed'))
    expect(statuses().some((text) => text.includes(failed) && text.includes('timeout'))).toBe(true)
    expect(statuses().some((text) => text.includes(String(i18n.global.t('gui.conversation.status.run_cancelled'))))).toBe(true)
    expect(statuses().some((text) => text.includes('/isolated/job') && text.includes('isolated path missing'))).toBe(true)
    expect(statuses().filter((text) => text.includes(String(i18n.global.t('gui.conversation.status.run_no_reply'))))).toHaveLength(1)
    expect(wrapper!.text()).not.toContain('gui.conversation.status.')
    expect(wrapper!.findAll('[data-test="tl-commands"]')).toHaveLength(1)
    expect(wrapper!.find('[data-test="conv-stop"]').exists()).toBe(false)
    const first = statuses()
    wrapper!.unmount()
    await open(lang) // a new panel, no local statuses or active run survive
    expect(statuses()).toEqual(first)
    await pickChat(B)
    await pickChat(A)
    expect(statuses()).toEqual(first)
    window.dispatchEvent(new Event('online'))
    await settle(2)
    expect(statuses()).toEqual(first)
    expect(JSON.stringify(raw)).toBe(before) // raw seq/body/source_run_id + command id/anchor/result unchanged
    expect(requestsOf('POST').every((request) => request.path.endsWith('/conversation/read'))).toBe(true)
    expect(requestsOf('PATCH')).toEqual([])
  })

  it('a page reload during a live wire preserves a leading reply and follows completion', async () => {
    const clock = fakeClock()
    raw = fixture()
    signedIn()
    installRoutes()
    // A real-shaped live detail names its AI in `provider` and its applied access.
    raw.runs = [{ ...raw.runs[0], status: 'running', end_reason: '', outcome: '', exit_code: null,
      provider: { id: 'fixture', name: 'isolated provider' }, source_access: 'read_write' }]
    raw.commands = []
    const turnsBefore = JSON.stringify(raw.turns)
    await open()
    expect(wrapper!.text()).toContain('isolated partial reply')
    wrapper!.unmount()
    await open()
    await clock.advance(2500); await settle(2)
    // The adopted run shows its AI and the access the server applied.
    expect(statuses()).toEqual([`${i18n.global.t('gui.conversation.status.run_running')} · isolated provider · ${i18n.global.t('gui.conversation.composer.source.edit')}`])
    expect(wrapper!.get('[data-test="conv-send"]').classes()).toContain('is-stop')
    raw.runs[0] = { ...raw.runs[0], status: 'finished', end_reason: 'exited', outcome: 'complete', exit_code: 0 }
    await clock.advance(2500); await settle(2)
    expect(statuses()).toEqual([])
    expect(wrapper!.text()).toContain('isolated partial reply')
    expect(wrapper!.find('[data-test="conv-stop"]').exists()).toBe(false)
    expect(JSON.stringify(raw.turns)).toBe(turnsBefore)
    expect(requestsOf('POST').every((request) => request.path.endsWith('/conversation/read'))).toBe(true)
    clock.restore()
  })

  it('normal stored exited/complete/0 reply has no false warning after a fresh mount', async () => {
    raw = fixture()
    signedIn()
    installRoutes()
    raw.runs = [{ ...raw.runs[0], run_id: 'normal', end_reason: 'exited', outcome: 'complete', exit_code: 0 }]
    raw.turns[1].source_run_id = 'normal'
    raw.commands = []
    await open()
    expect(statuses()).toEqual([])
    expect(wrapper!.text()).toContain('isolated partial reply')
    wrapper!.unmount()
    await open()
    expect(statuses()).toEqual([])
  })

  it('renders read-unconfirmed and actual failure together, clears only uncertainty after recovery', async () => {
    const clock = fakeClock()
    raw = fixture()
    signedIn()
    installRoutes()
    raw.runs = [raw.runs[0]]
    raw.commands = []
    getFailure = true
    await open()
    await clock.advance(5000); await settle(2)
    expect(statuses().some((s) => s.includes(String(i18n.global.t('gui.conversation.status.run_query_unconfirmed'))))).toBe(true)
    expect(statuses().some((s) => s.includes('timeout'))).toBe(true)
    expect(statuses().some((s) => s.includes(String(i18n.global.t('gui.conversation.status.run_no_reply'))))).toBe(false)
    expect(wrapper!.find('[data-test="conv-stop"]').exists()).toBe(false)
    getFailure = false
    // Returning to the active panel performs catch-up; online now resumes only interrupted submissions.
    window.dispatchEvent(new Event('focus'))
    await clock.advance(2500)
    await settle(2)
    expect(statuses()).toHaveLength(1)
    expect(statuses()[0]).toContain('timeout')
    expect(wrapper!.text()).toContain('isolated partial reply')
    clock.restore()
  })
})

async function pickChat(id: string) {
  await wrapper!.get('[data-test=conv-list-btn]').trigger('click')
  await settle()
  await wrapper!.get(`[data-chat-id='${id}']`).trigger('click')
  await settle()
}
