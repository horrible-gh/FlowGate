import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { cancelRun, fetchActivities, fetchChatRuns, fetchRun, fetchTurns, postTurn } from '@/features/conversation/api'
import { createHttpConversationSource } from '@/features/conversation/conversationSource'

const A = 'p.m.0001.0002-CH'

const sent = (method: string, path: string): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === method && request.path === path)

beforeEach(() => {
  signedIn()
})

describe('run and turn DTO boundaries', () => {
  it.each(['run-7', null, undefined])('source_run_id=%s survives GET and POST turn adaptation', async (id) => {
    const wire = { seq: 2, speaker: 'ai', body: 'fixture', ...(id === undefined ? {} : { source_run_id: id }) }
    apiFake.on(`GET /api/v1/documents/${A}/conversation/turns`, apiFake.ok({ turns: [wire], head_seq: 2 }))
    expect((await fetchTurns(A, { afterSeq: 0, limit: 50 })).turns[0].sourceRunId).toBe(id ?? null)
    apiFake.on(`POST /api/v1/documents/${A}/conversation/turn`, apiFake.ok({ turn: wire, head_seq: 2 }))
    expect((await postTurn(A, { body: 'fixture', idempotencyKey: 'isolated', basedOnSeq: 1 })).turn?.sourceRunId).toBe(id ?? null)
  })

  it.each([
    ['complete', 0], ['none', 3], ['partial', null], ['future-value', 0], [null, null], [undefined, undefined],
  ])('preserves outcome=%s, exit_code=%s, and exact membership', async (outcome, exitCode) => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status: 'finished', end_reason: 'exited', outcome,
      exit_code: exitCode, doc_ref: A, action_scope: 'chat', group_id: 'p.m.0001' }))
    const dto = await fetchRun('r1')
    expect(dto).toMatchObject({ runId: 'r1', status: 'finished', endReason: 'exited', outcome: outcome ?? null, exitCode: exitCode ?? null,
      docRef: A, actionScope: 'chat', groupId: 'p.m.0001' })
    expect(sent('GET', '/api/v1/ai-invoke/r1')).toHaveLength(1)
  })

  it('does not disguise missing/unknown status or an explicit mismatched run id', async () => {
    apiFake.on('GET /api/v1/ai-invoke/r1',
      apiFake.ok({ run_id: 'other', status: 'future', outcome: 'future', exit_code: '0' }),
      apiFake.ok({}))
    expect(await fetchRun('r1')).toMatchObject({ runId: 'other', status: 'unknown', outcome: 'future', exitCode: null })
    expect(await fetchRun('r1')).toMatchObject({ status: 'unknown', outcome: null, exitCode: null, docRef: null })
  })

  it('preserves the real running wire without inventing its missing doc_ref or terminal fields', async () => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status: 'running', action_scope: 'chat', group_id: 'p.m.0001' }))
    expect(await fetchRun('r1')).toMatchObject({ runId: 'r1', status: 'running', actionScope: 'chat', groupId: 'p.m.0001',
      docRef: null, outcome: null, exitCode: null, endReason: null })
  })

  it('keeps remote diagnostic cause/message/workdir on actual failure', async () => {
    const remote = { cause: 'workdir_missing', workdir: '/isolated/job', message: 'isolated workdir missing' }
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status: 'finished', end_reason: 'all_providers_failed',
      doc_ref: A, outcome: 'none', exit_code: null, fallback_history: [{ detail: 'isolated failure', remote_final: remote }] }))
    expect((await fetchRun('r1')).failure).toEqual({ ...remote, detail: 'isolated failure' })
  })

  it('connects the finite existing list API without assuming list action_scope or exit_code', async () => {
    apiFake.on('GET /api/v1/ai-invoke/runs', apiFake.ok({ items: [{ run_id: 'r1', doc_ref: A }, { run_id: 'foreign', doc_ref: 'other' }], total: 3, has_more: true }))
    const source = createHttpConversationSource()
    expect(await source.listRuns({ projectId: 'p', groupId: 'p.m.0001' }, 500)).toEqual({
      items: [{ runId: 'r1', docRef: A }, { runId: 'foreign', docRef: 'other' }], total: 3, hasMore: true,
    })
    expect(sent('GET', '/api/v1/ai-invoke/runs')[0]!.query).toEqual({ group_id: 'p.m.0001', limit: '100' })
  })

  it('incomplete/malformed list fields do not mean history absent', async () => {
    apiFake.on('GET /api/v1/ai-invoke/runs',
      apiFake.ok({}),
      apiFake.ok({ items: [{}, { run_id: 'r1', doc_ref: A }], total: 2, has_more: false }))
    expect(await fetchChatRuns({ projectId: 'p', groupId: 'p.m.0001' }, 20)).toEqual({ items: [], total: null, hasMore: true })
    expect((await fetchChatRuns({ projectId: 'p', groupId: 'p.m.0001' }, 20)).hasMore).toBe(true)
  })
})

describe('request-leaving signal of the run, turn and activity reads', () => {
  const RUN = '/api/v1/ai-invoke/r1'
  const TURNS = `/api/v1/documents/${A}/conversation/turns`
  const ACTIVITY = `/api/v1/chat-activity/${A}`

  /** The paths reported as leaving, in order; each one may start a permission round. */
  function listen(): string[] {
    const signals: string[] = []
    onTestFinished(onRequestLeaving((path) => { signals.push(path) }))
    return signals
  }

  it('reports nothing for repeated run reads and once for the stop the person sends', async () => {
    const signals = listen()
    apiFake.on(`GET ${RUN}`, apiFake.ok({ run_id: 'r1', status: 'running' }))
    apiFake.on(`POST ${RUN}/cancel`, apiFake.ok({}))
    for (let n = 0; n < 3; n += 1) await fetchRun('r1')
    expect(sent('GET', RUN)).toHaveLength(3)
    expect(signals).toEqual([])
    await cancelRun('r1')
    expect(signals).toEqual([`${RUN}/cancel`])
  })

  it.each([
    ['turns', TURNS, (background?: boolean) => fetchTurns(A, { afterSeq: 0, limit: 50, ...(background ? { background } : {}) })],
    ['activities', ACTIVITY, (background?: boolean) => (background ? fetchActivities(A, { background }) : fetchActivities(A))],
  ])('reports a read of the %s unless the caller marks it as background', async (_name, path, read) => {
    const signals = listen()
    apiFake.on(`GET ${path}`, apiFake.ok({}))
    await read(true)
    expect(signals).toEqual([])
    await read()
    expect(signals).toEqual([path])
    // The mark stays in the client: both requests look the same to the server.
    const [marked, plain] = sent('GET', path)
    expect(marked!.query).toEqual(plain!.query)
  })
})

describe('run diagnostic DTO', () => {
  it.each([true, false, null, undefined])('maps succeeded=%s and server diagnostics without inferring success', async (succeeded) => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status: 'finished', end_reason: 'exited', outcome: 'complete',
      exit_code: null, ...(succeeded === undefined ? {} : { succeeded }), stop_code: 'chain_completed',
      api_turns_used: 7, provider_id: 'api-provider', doc_ref: A }))
    expect(await fetchRun('r1')).toMatchObject({ succeeded: succeeded ?? null, stopCode: 'chain_completed',
      apiTurnsUsed: 7, providerId: 'api-provider', exitCode: null })
  })

  it.each([{}, { succeeded: 'true', stop_code: 1, api_turns_used: '7', provider_id: false }])('keeps absent/malformed diagnostic fields null: %j', async (fields) => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok(fields))
    expect(await fetchRun('r1')).toMatchObject({ succeeded: null, stopCode: null, apiTurnsUsed: null, providerId: null })
  })

  it.each(['running', 'cancelling', 'pause_requested'])('%s remains nonterminal without inventing doc_ref', async (status) => {
    apiFake.on('GET /api/v1/ai-invoke/r1', apiFake.ok({ run_id: 'r1', status, action_scope: 'chat', group_id: 'p.m.0001',
      succeeded: false, api_turns_used: 0 }))
    expect(await fetchRun('r1')).toMatchObject({ status: 'running', docRef: null, succeeded: false, apiTurnsUsed: 0 })
  })
})
