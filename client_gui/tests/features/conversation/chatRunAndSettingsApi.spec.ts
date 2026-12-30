import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import {
  ConversationRequestError,
  cancelRun,
  fetchActiveChatRun,
  fetchChatSettings,
  fetchProviders,
  fetchRun,
  fetchTurns,
  issueChatMention,
  registerEdgeAllowance,
  saveChatSettings,
  splitGroupId,
  startChatRun,
} from '@/features/conversation/api'
import { createHttpConversationSource } from '@/features/conversation/conversationSource'

const CHAT = 'flowgate.v02.0031.0003-CH'

const sent = (method: string, path: string): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === method && request.path === path)
const lastSent = (method: string, path: string): RecordedRequest => {
  const list = sent(method, path)
  return list[list.length - 1]!
}

// The optional detail fields a bare answer leaves null (verdict / stop code / API turns).
const NO_EXTRA_DETAIL = { succeeded: null, stopCode: null, apiTurnsUsed: null, providerId: null, providerName: null,
  sourceAccess: null, startedAt: null }

beforeEach(() => {
  signedIn()
})

describe('AI run', () => {
  it('lists providers of the project', async () => {
    apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'a', name: 'Opus 5' }, { id: 'b' }], default_provider_id: 'b' }))
    expect(await fetchProviders('flowgate')).toEqual({ providers: [{ id: 'a', name: 'Opus 5' }, { id: 'b', name: 'b' }], defaultProviderId: 'b' })
    expect(lastSent('GET', '/api/v1/ai-invoke/providers').query).toEqual({ project: 'flowgate' })
  })

  it('starts a chat run with action_scope chat, reads, cancels and finds the active one', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r1' }))
    expect(await startChatRun('flowgate.v02.0031.0003-CH', 'a')).toBe('r1')
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).toEqual({
      project: 'flowgate',
      module: 'v02',
      group: '0031',
      doc_ref: 'flowgate.v02.0031.0003-CH',
      action_scope: 'chat',
      mode: 'single',
      provider_id: 'a',
    })
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ status: 'finished', end_reason: 'cancelled' }))
    expect(await fetchRun('r1')).toEqual({ runId: 'r1', status: 'finished', endReason: 'cancelled', outcome: null, exitCode: null, docRef: null, actionScope: null, groupId: null, finishedAt: null, ...NO_EXTRA_DETAIL })
    apiFake.on('POST /api/v1/ai-invoke/r1/cancel', apiFake.ok({}))
    await cancelRun('r1')
    expect(lastSent('POST', '/api/v1/ai-invoke/r1/cancel').body).toEqual({})
    apiFake.on('GET /api/v1/ai-invoke/active',
      apiFake.ok({ active: true, run_id: 'r2', status: 'running', doc_ref: 'flowgate.v02.0031.0003-CH' }),
      apiFake.ok({ active: true, run_id: 'r3', status: 'running', doc_ref: 'other' }))
    expect(await fetchActiveChatRun('flowgate.v02.0031.0003-CH')).toBe('r2')
    expect(lastSent('GET', '/api/v1/ai-invoke/active').query).toEqual({ group_id: 'flowgate.v02.0031' })
    expect(await fetchActiveChatRun('flowgate.v02.0031.0003-CH')).toBeNull()
  })

  it('a run that started no connection carries its last failure', async () => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ status: 'finished', end_reason: 'all_providers_failed', fallback_history: [{
      reason: 'spawn_failed',
      detail: 'remote_agent_rejected: workdir_missing: workspace: "/tmp/flowgate/job_1" is invalid: does not exist',
      remote_final: { code: 'remote_agent_rejected', cause: 'workdir_missing', workdir: '/tmp/flowgate/job_1',
        message: 'workspace: "/tmp/flowgate/job_1" is invalid: does not exist' },
    }] }))
    expect(await fetchRun('r1')).toEqual({ runId: 'r1', status: 'finished', endReason: 'all_providers_failed', outcome: null, exitCode: null, docRef: null, actionScope: null, groupId: null, finishedAt: null, ...NO_EXTRA_DETAIL, failure: {
      cause: 'workdir_missing', workdir: '/tmp/flowgate/job_1',
      message: 'workspace: "/tmp/flowgate/job_1" is invalid: does not exist',
      detail: 'remote_agent_rejected: workdir_missing: workspace: "/tmp/flowgate/job_1" is invalid: does not exist',
    } })
    apiFake.on('GET /api/v1/ai-invoke/r2', apiFake.ok({ status: 'finished', end_reason: 'all_providers_failed', fallback_history: [{ detail: 'exit 2 within 1s' }] }))
    expect((await fetchRun('r2')).failure).toEqual({ cause: null, message: null, workdir: null, detail: 'exit 2 within 1s' })
    apiFake.on('GET /api/v1/ai-invoke/r3', apiFake.ok({ status: 'finished', end_reason: 'exited', fallback_history: [{ detail: 'x' }] }))
    expect(await fetchRun('r3')).toEqual({ runId: 'r3', status: 'finished', endReason: 'exited', outcome: null, exitCode: null, docRef: null, actionScope: null, groupId: null, finishedAt: null, ...NO_EXTRA_DETAIL })
  })

  it('reads the AI and the applied read / edit access of a live and a finished run', async () => {
    // Live: the AI is the `provider` object; before it spawned one, the pinned `requested_provider_id`.
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status: 'running', started_at: '2026-11-12T07:50:00+09:00',
      provider: { id: 'aip_1', name: 'Claude Opus 5.5 (AG)' }, source_access: 'read_write' }))
    expect(await fetchRun('r1')).toMatchObject({ status: 'running', providerId: 'aip_1', providerName: 'Claude Opus 5.5 (AG)',
      sourceAccess: 'read_write', startedAt: '2026-11-12T07:50:00+09:00' })
    apiFake.on('GET /api/v1/ai-invoke/r2', apiFake.ok({ run_id: 'r2', status: 'running', provider: null, requested_provider_id: 'aip_2', source_access: 'read' }))
    expect(await fetchRun('r2')).toMatchObject({ providerId: 'aip_2', providerName: null, sourceAccess: 'read' })
    // Finished: `provider_id` / `provider_name`; an unknown access value is not guessed.
    apiFake.on('GET /api/v1/ai-invoke/r3', apiFake.ok({ run_id: 'r3', status: 'finished', provider_id: 'aip_3', provider_name: 'Sonnet', source_access: 'edit' }))
    expect(await fetchRun('r3')).toMatchObject({ providerId: 'aip_3', providerName: 'Sonnet', sourceAccess: null })
    // an execute-mode run is a read token that may run commands — shown as "execute", not "read".
    apiFake.on('GET /api/v1/ai-invoke/r4', apiFake.ok({ run_id: 'r4', status: 'running', source_access: 'read', command_access: 'execute' }))
    expect(await fetchRun('r4')).toMatchObject({ sourceAccess: 'execute' })
    apiFake.on('GET /api/v1/ai-invoke/r5', apiFake.ok({ run_id: 'r5', status: 'running', source_access: 'read_write', command_access: 'execute' }))
    expect(await fetchRun('r5')).toMatchObject({ sourceAccess: 'read_write' })
  })

  it('names the press with client_request_id and maps 409 start_pending', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start',
      apiFake.ok({ ok: true, run_id: 'r1', replayed: true }),
      httpError(409, { code: 'start_pending', message: 'still starting' }))
    expect(await startChatRun('flowgate.v02.0031.0003-CH', 'a', 'run-1b2c3d4e')).toBe('r1')
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).toEqual({
      project: 'flowgate',
      module: 'v02',
      group: '0031',
      doc_ref: 'flowgate.v02.0031.0003-CH',
      action_scope: 'chat',
      mode: 'single',
      provider_id: 'a',
      client_request_id: 'run-1b2c3d4e',
    })
    const error = await startChatRun('p.m.0001.0002-CH', 'a', 'run-1b2c3d4e').catch((e) => e)
    expect(error).toMatchObject({ status: 409, code: 'start_pending' })
  })

  it('carries the mode the screen shows as client_source_access_mode', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r1' }))
    expect(await startChatRun(CHAT, 'a', 'run-1', 'stored', 'read_only')).toBe('r1')
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).toMatchObject({
      client_request_id: 'run-1', client_provider_origin: 'stored', client_source_access_mode: 'read_only' })
  })

  it('carries the messages waiting for the answer as pending_message_seqs, and no field without one', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r1' }))
    await startChatRun(CHAT, 'a', 'run-1', 'stored', 'read_only', undefined, [2, 4])
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).toMatchObject({ pending_message_seqs: [2, 4] })
    await startChatRun(CHAT, 'a', 'run-2', 'stored', 'read_only', undefined, [])
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).not.toHaveProperty('pending_message_seqs')
  })

  it('carries code and run id of a 409 run_in_progress', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', httpError(409, { code: 'run_in_progress', run_id: 'r9' }))
    const error = await startChatRun('p.m.0001.0002-CH', null).catch((e) => e)
    expect(error).toMatchObject({ status: 409, code: 'run_in_progress', runId: 'r9' })
  })
})

describe('allow once', () => {
  it('registers with an empty body and starts the call with the id', async () => {
    const path = `/api/v1/documents/${CHAT}/conversation/turns/7/edge-allowance`
    apiFake.on(`POST ${path}`, apiFake.ok({ ok: true, allowance: { allowance_id: 'allow-7', state: 'waiting', doc_id: CHAT, turn_seq: 7 } }),
      httpError(409, { detail: { code: 'chat_edge_allowance_used', message: 'used' } }))
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r1' }))
    expect(await registerEdgeAllowance(CHAT, 7)).toBe('allow-7')
    expect(sent('POST', path).map((request) => request.body)).toEqual([{}])
    await expect(registerEdgeAllowance(CHAT, 7)).rejects.toMatchObject({ status: 409, code: 'chat_edge_allowance_used' })
    await startChatRun(CHAT, 'a', 'run-1', 'stored', 'edit', 'allow-7')
    expect(lastSent('POST', '/api/v1/ai-invoke/start').body).toMatchObject({
      client_request_id: 'run-1', action_scope: 'chat', edge_allowance_id: 'allow-7' })
  })

  it('reads edge_context of a turn', async () => {
    const wire = (seq: number, edge_context: unknown) => ({ seq, speaker: 'ai', body: 'x', created_at: null, edge_context })
    apiFake.on(`GET /api/v1/documents/${CHAT}/conversation/turns`, apiFake.ok({ turns: [
      wire(1, null),
      wire(2, { fallback: true, allow: null }),
      wire(3, { fallback: false, allow: { text: null, action: 'card_run', missing_steps: ['design', 'odd'], participant_key: 'me', allowed: true } }),
      wire(4, { fallback: false, allow: { text: null, action: null, missing_steps: [], participant_key: 'me', allowed: false } }),
    ] }))
    expect((await fetchTurns(CHAT, {})).turns.map((t) => t.edgeContext)).toEqual([
      undefined,
      { fallback: true, allow: null },
      { fallback: false, allow: { text: null, action: 'card_run', missingSteps: ['design'], participantKey: 'me', allowed: true } },
      { fallback: false, allow: null },
    ])
  })
})

describe('chat settings / mention', () => {
  it('normalizes settings and fails closed on unknown source modes', async () => {
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({
      settings: { send_action: 'invoke_ai', context_mode: 'all', context_turns: 15, source_access_mode: 'edit_once' },
      domain: { context_turns_presets: [10, 20], context_turns_min: 1, context_turns_max: 100, source_access_mode: ['read_only', 'weird', 'edit_once'] },
    }))
    expect(await fetchChatSettings()).toEqual({
      sendAction: 'invoke_ai',
      contextMode: 'all',
      contextTurns: 15,
      checkpointMaxTurns: 5,
      sourceAccessMode: 'edit_once',
      sourceAccessHeldByCard: false,
      sourceAccessScope: null,
      contextTurnsPresets: [10, 20],
      contextTurnsMin: 1,
      contextTurnsMax: 100,
      sourceAccessModes: ['read_only', 'edit_once'],
      commandPolicy: 'user_approval',
      caseSelfCheckAutoApprove: false,
      edgeContextLevel: 'base',
      edgeContextName: null,
      timeoutSeconds: null,
      commandTimeoutSeconds: null,
      cardFollowupLimit: null,
      providerId: null,
    })
    expect(lastSent('GET', '/api/v1/me/chat-settings').query).toEqual({})
  })

  it('reads my execution limits and the Flow AI from /me/chat-settings', async () => {
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({
      settings: { timeout_seconds: 3600, command_timeout_seconds: 0, card_followup_limit: 2, provider_id: 'sonnet' }, domain: {},
    }))
    const settings = await fetchChatSettings({ projectId: 'p', groupId: 'p.m.0001' })
    expect([settings.timeoutSeconds, settings.commandTimeoutSeconds, settings.cardFollowupLimit, settings.providerId]).toEqual([3600, 0, 2, 'sonnet'])
    expect(lastSent('GET', '/api/v1/me/chat-settings').query).toEqual({ project_id: 'p', group_id: 'p.m.0001' })
  })

  it('asks for the mode of the open chat and reads the one that waits for its answer to end', async () => {
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({
      settings: { source_access_mode: 'read_only' }, source_access_next_mode: 'edit', domain: {},
    }))
    const settings = await fetchChatSettings({ projectId: 'p', groupId: 'p.m.0001' }, 'p.m.0001.0002-CH')
    expect([settings.sourceAccessMode, settings.sourceAccessNextMode]).toEqual(['read_only', 'edit'])
    expect(lastSent('GET', '/api/v1/me/chat-settings').query)
      .toEqual({ project_id: 'p', group_id: 'p.m.0001', chat_doc_id: 'p.m.0001.0002-CH' })
  })

  it('tells a read shown only because a card holds the Flow from any other', async () => {
    const answer = { settings: { source_access_mode: 'read_only' }, domain: {} }
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({ ...answer, source_access_held_by_card: true }))
    expect((await fetchChatSettings()).sourceAccessHeldByCard).toBe(true)
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok(answer))
    expect((await fetchChatSettings()).sourceAccessHeldByCard).toBe(false)
  })

  it('keeps the four source modes in button order whatever order the server lists them', async () => {
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({
      settings: { source_access_mode: 'execute' },
      domain: { source_access_mode: ['edit_once', 'edit', 'execute', 'read_only'] },
    }))
    const settings = await fetchChatSettings()
    expect(settings.sourceAccessMode).toBe('execute')
    expect(settings.sourceAccessModes).toEqual(['read_only', 'execute', 'edit_once', 'edit'])
  })

  it('defaults the context-turns cap to 999 when the server sends no domain', async () => {
    apiFake.on('GET /api/v1/me/chat-settings', apiFake.ok({ settings: {}, domain: {} }))
    expect((await fetchChatSettings()).contextTurnsMax).toBe(999)
  })

  it('reads command_policy and falls back to user_approval on an unknown value', async () => {
    apiFake.on('GET /api/v1/me/chat-settings',
      apiFake.ok({ settings: { command_policy: 'always_approve' }, domain: {} }),
      apiFake.ok({ settings: { command_policy: 'weird' }, domain: {} }))
    expect((await fetchChatSettings()).commandPolicy).toBe('always_approve')
    expect((await fetchChatSettings()).commandPolicy).toBe('user_approval')
  })

  it('reads and saves the edge level, takes its name from the server and an unknown level as base', async () => {
    apiFake.on('GET /api/v1/me/chat-settings',
      apiFake.ok({ settings: { edge_context_level: 'mid' }, domain: {}, edge_context: { name: 'Edge name' } }),
      apiFake.ok({ settings: { edge_context_level: 'odd' }, domain: {} }))
    expect(await fetchChatSettings()).toMatchObject({ edgeContextLevel: 'mid', edgeContextName: 'Edge name' })
    expect(await fetchChatSettings()).toMatchObject({ edgeContextLevel: 'base', edgeContextName: null })
    apiFake.on('PATCH /api/v1/me/chat-settings', apiFake.ok({ settings: { edge_context_level: 'high' }, domain: {} }))
    expect((await saveChatSettings({ edge_context_level: 'high' })).edgeContextLevel).toBe('high')
    expect(lastSent('PATCH', '/api/v1/me/chat-settings').body).toEqual({ edge_context_level: 'high' })
  })

  it('patches only the fields given', async () => {
    apiFake.on('PATCH /api/v1/me/chat-settings', apiFake.ok({ settings: { source_access_mode: 'edit' }, domain: {} }))
    const saved = await saveChatSettings({ source_access_mode: 'edit' })
    expect(lastSent('PATCH', '/api/v1/me/chat-settings').body).toEqual({ source_access_mode: 'edit' })
    expect(saved.sourceAccessMode).toBe('edit')
    expect(saved.sourceAccessModes).toEqual([])
  })

  it('issues the compact chat mention through /token/issue', async () => {
    apiFake.on('POST /api/v1/token/issue', apiFake.ok({ mention: '@ai read …' }), apiFake.ok({}))
    expect(await issueChatMention('flowgate.v02.0031.0003-CH')).toBe('@ai read …')
    expect(lastSent('POST', '/api/v1/token/issue').body).toEqual({
      project: 'flowgate',
      module: 'v02',
      group: '0031',
      doc_ref: 'flowgate.v02.0031.0003-CH',
      action_scope: 'chat',
    })
    await expect(issueChatMention('flowgate.v02.0031.0003-CH')).rejects.toBeInstanceOf(ConversationRequestError)
  })
})

describe('HTTP source', () => {
  it('is connected to the production contract and has no push channel', async () => {
    const source = createHttpConversationSource()
    expect(source.supportsActivities).toBe(true)
    expect(source.subscribeActivities).toBeUndefined()
    apiFake.on(`GET /api/v1/chat-activity/${CHAT}`, apiFake.ok({ ok: true, commands: [], changes: [] }))
    expect(await source.listActivities(CHAT)).toEqual([])
    expect(sent('GET', `/api/v1/chat-activity/${CHAT}`)).toHaveLength(1)
    apiFake.on('POST /api/v1/chat-commands/k/decision', apiFake.ok({ ok: true, request: { request_id: 'k', status: 'approved' } }))
    expect((await source.decideCommand('c', 'k', 'approve')).state).toBe('approved')
    expect(lastSent('POST', '/api/v1/chat-commands/k/decision').body).toEqual({ decision: 'approve' })
  })

  it('splits group ids', () => {
    expect(splitGroupId('flowgate.v02.0031')).toEqual({ project: 'flowgate', module: 'v02', group: '0031' })
    expect(splitGroupId('flowgate.v02')).toBeNull()
  })
})
