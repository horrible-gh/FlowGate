// Run preparation: the default identity path, the stage and code of each refusal, the new error codes, and the
// persisted failure diagnostics. Runs on the real shared api over apiFake; the flow run calls go through the real
// feature modules.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { HOLD_MAX_MS } from '@shared/connectionGate'
import { connectionLost } from '@shared/connectionStatus'
import { startFlowRun, fetchCurrentFlowRun, pauseFlowRun, resumeFlowRun, stopFlowRun, lookupFlowRunCommand, voidFlowRunCommand } from '@/features/project/flowRunApi'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { createFlowRunControl, createFlowRunState, type FlowRunState, type FlowRunControlDeps } from '@/features/designer/center/run/flowRunControl'
import { createRunCommandStore, runCommandKey, runCommandOrphanKey, COMMAND_UUID, STALE_AFTER_MS, type CommandStorage } from '@/features/designer/center/run/runCommandStore'
import { createRunCommandLock, RUN_COMMAND_LOCK_PREFIX } from '@/features/designer/center/run/runCommandLock'
import { recentRunFailureDiagnostics, RUN_FAILURE_DIAGNOSTICS_KEY, RUN_FAILURE_DIAGNOSTICS_LIMIT, type RunFailureDiagnostic } from '@/features/designer/center/run/runFailureDiagnostic'
import { runErrorText } from '@/features/designer/shell/runFailureToast'
import { AiRequestError } from '@/features/ai/api'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import ko from '@/app/i18n/ko'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'

registerAppMessages(i18n)
i18n.global.locale.value = 'ko'
const words = (e: any) => runErrorText(e, (k, v) => v ? i18n.global.t(k, v) : i18n.global.t(k), k => i18n.global.te(k))

/** The server's own format check (run_request.py). */
const SERVER_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const owner = { username: 'kim', projectId: 'p', flowId: 'f' }
const RUNS = '/api/v1/flows/f/runs'
const NEW_CODES = ['run_user_unknown', 'run_server_no_answer', 'run_command_mode_requires_void',
  'run_command_invalid_identity', 'run_command_busy', 'run_command_unresolved', 'internal_error', 'client_error', 'ai_setup_check_failed'] as const
const rawRun = (status = 'idle', seq = 0) => ({ run_id: 'run_1', flow_id: 'f', status, last_event_seq: seq, idle_reason: status === 'idle' ? 'step_done' : null })
const created = (body: { command_request_id: string }) => apiFake.ok({ run: rawRun('idle', 1),
  command: { command_request_id: body.command_request_id, run_id: 'run_1', command_seq: 1, replayed: false } }, 201)

let clock: FakeClock
const STEP_MS = 50

/** Runs the fake clock in small steps until the work settles, so the timers it waits for (retries, probes) fire. */
async function drive<T>(work: Promise<T>, stepMs = STEP_MS): Promise<T> {
  const box: { result?: { ok: T } | { error: unknown } } = {}
  void work.then((ok) => { box.result = { ok } }, (error: unknown) => { box.result = { error } })
  for (let i = 0; i < 1000 && !box.result; i += 1) {
    await settle()
    if (box.result) break
    await clock.advance(stepMs)
  }
  if (!box.result) throw new Error('drive: the work did not finish')
  if ('error' in box.result) throw box.result.error
  return box.result.ok
}

/** Lets a connection that was reported lost come back (its probe runs on the fake clock). */
async function recover() {
  for (let i = 0; i < 10 && connectionLost.value; i += 1) await clock.advance(HOLD_MAX_MS)
}

/** Fills the real browser storage to its quota: not even one more character fits. */
function fillStorage(key: string) {
  let text = ''
  for (let size = 4_194_304; size >= 1; size = Math.floor(size / 2)) {
    for (;;) {
      try { localStorage.setItem(key, text + 'x'.repeat(size)); text += 'x'.repeat(size) } catch { break }
    }
  }
  expect(() => localStorage.setItem('one-more', 'x')).toThrow()
}

async function startPosts(): Promise<RecordedRequest[]> {
  await settle()
  return apiFake.requests.filter(r => r.method === 'POST' && r.path === RUNS)
}

function source() {
  return createServerFlowGraphSource({ loadFlowCanvas: vi.fn(), saveFlowCanvasLayout: vi.fn(),
    loadFlowRun: fetchCurrentFlowRun, startFlowRun, pauseFlowRun, stopFlowRun, resumeFlowRun, lookupFlowRunCommand, voidFlowRunCommand })
}
function control(extra: Partial<FlowRunControlDeps> = {}, run: any = null) {
  const states = reactive<Record<string, FlowRunState>>({ f: { ...createFlowRunState(), readState: 'read', run } })
  const diagnose = vi.fn<(r: RunFailureDiagnostic) => void>()
  const deps: FlowRunControlDeps = { source: source(), projectId: () => 'p', isOpen: () => true, username: () => 'kim',
    prepare: vi.fn(async () => true), diagnose, refresh: () => {}, ...extra }
  return { states, diagnose, ctl: createFlowRunControl(deps, states) }
}

beforeEach(() => {
  clock = fakeClock()
  apiFake.on('GET /auth/connection-check', apiFake.ok({}))
  apiFake.on('GET /api/v1/flows/:flowId/runs/current', apiFake.ok({ run: null }))
  apiFake.on('GET /api/v1/flows/:flowId/runs/commands/:commandRequestId', apiFake.ok({ found: false }))
  apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => created(request.body as { command_request_id: string }))
})

describe('run preparation on the default identity path', () => {
  it('default store without injection sends v4 ids for next and all and clears its record', async () => {
    const seen: { journaled: boolean; leased: boolean }[] = []
    apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
      const body = request.body as { command_request_id: string }
      // Inside the start request: the identity is journaled and the cross-tab lease is held.
      seen.push({ journaled: localStorage.getItem(runCommandOrphanKey(owner) + body.command_request_id) !== null,
        leased: Object.keys(localStorage).some(k => k.startsWith(RUN_COMMAND_LOCK_PREFIX)) })
      return created(body)
    })
    const { ctl, states } = control()
    for (const mode of ['next', 'all'] as const) {
      expect(await drive(ctl.run('f', mode))).toBe(true)
      expect(states.f.error).toBeNull()
    }
    const sent = (await startPosts()).map(r => r.body as { mode: string; command_request_id: string })
    expect(sent.map(b => b.mode)).toEqual(['step', 'full'])
    for (const body of sent) { expect(body.command_request_id).toMatch(SERVER_V4); expect(body.command_request_id).toMatch(COMMAND_UUID) }
    expect(new Set(sent.map(b => b.command_request_id)).size).toBe(2)
    expect(seen).toHaveLength(2)
    expect(seen.every(s => s.journaled && s.leased)).toBe(true)
    // Success clears the record; the cross-tab lease is released.
    expect(Object.keys(localStorage).filter(k => k.startsWith('flowgate.runCommand'))).toEqual([])
  })

  it('a TypeError from the identity source is a named client_error at prepare, never silent', async () => {
    const store = createRunCommandStore({ storage: () => localStorage, uuid: () => { throw new TypeError('crypto.randomUUID is not a function at secret C:\\stack') } })
    const { ctl, states, diagnose } = control({ commandStore: store })
    expect(await drive(ctl.run('f', 'next'))).toBe(false)
    const e = states.f.error!
    expect(e).toMatchObject({ code: 'client_error', stage: 'prepare', outcome: 'failed', commandRequestId: null, errorName: 'TypeError', message: '' })
    expect(await startPosts()).toHaveLength(0)
    const record = diagnose.mock.calls.at(-1)![0]
    expect(record).toMatchObject({ code: 'client_error', stage: 'prepare', errorName: 'TypeError' })
    expect(JSON.stringify({ e, record })).not.toMatch(/randomUUID is not|secret|stack/)
    const text = words(e)
    expect(text).toContain('실행 준비 요청을 처리하지 못했습니다.')
    expect(text).toContain(ko.designer.top.run_errors.client_error)
    expect(text).not.toContain('gui.designer.top.')
  })
})

describe('run preparation refusals, codes and diagnostics', () => {
  it('no username: command_lookup / run_user_unknown, nothing sent', async () => {
    const { ctl, states } = control({ username: () => null, commandStore: createRunCommandStore({ storage: () => localStorage }) })
    expect(await drive(ctl.run('f', 'all'))).toBe(false)
    expect(states.f.error).toMatchObject({ stage: 'command_lookup', code: 'run_user_unknown', outcome: 'failed' })
    expect(words(states.f.error)).toContain(ko.designer.top.run_errors.run_user_unknown)
    expect(await startPosts()).toHaveLength(0)
  })

  it('a corrupt record does not stop the click', async () => {
    localStorage.setItem(runCommandKey(owner), '{bad')
    const { ctl, states } = control({ commandStore: createRunCommandStore({ storage: () => localStorage }) })
    expect(await drive(ctl.run('f', 'next'))).toBe(true)
    expect(await startPosts()).toHaveLength(1)
    expect(states.f.error).toBeNull()
    expect(localStorage.getItem(runCommandKey(owner))).toBeNull()
  })

  it('a record of the other mode the server never settles ends the click at the limit, with no start and its bytes kept', async () => {
    localStorage.setItem(runCommandKey(owner), JSON.stringify({ v: 1, commandRequestId: '12345678-1234-4567-89ab-123456789abc', ...owner, mode: 'full', createdAt: Date.now(), attempts: 1, state: 'unconfirmed' }))
    const before = localStorage.getItem(runCommandKey(owner))
    apiFake.on('POST /api/v1/flows/:flowId/runs/commands/:commandRequestId/void', httpError(503, {}))
    const { ctl, states } = control({ commandStore: createRunCommandStore({ storage: () => localStorage }) })
    expect(await drive(ctl.run('f', 'next'), 1_000)).toBe(false)
    expect(await startPosts()).toHaveLength(0)
    expect(localStorage.getItem(runCommandKey(owner))).toBe(before)
    expect(states.f.error).toMatchObject({ stage: 'command_lookup', code: 'run_server_no_answer', outcome: 'failed' })
    expect(words(states.f.error)).toContain(ko.designer.top.run_errors.run_server_no_answer)
    ctl.clear()
    await recover()
  })

  it('a role check that fails while the server is away is asked again when the server is back', async () => {
    let away = true
    apiFake.on('GET /api/v1/flows/:flowId/runs/current', () => (away ? networkError() : apiFake.ok({ run: null })))
    const beforePrepare = vi.fn(async () => { if (away) throw new AiRequestError('private message', null, []); return true })
    const { ctl, states } = control({ beforePrepare, commandStore: createRunCommandStore({ storage: () => localStorage }) })
    const clicked = drive(ctl.run('f', 'next'), 1_000)
    await settle()
    expect(states.f.action).toBe('next')
    away = false
    expect(await clicked).toBe(true)
    expect(beforePrepare).toHaveBeenCalledTimes(2)
    expect(states.f.error).toBeNull()
    expect(await startPosts()).toHaveLength(1)
    await recover()
  })

  it.each(['next', 'all'] as const)('%s runs at the first click on the default store while the browser storage is full', async (mode) => {
    fillStorage('unrelated')
    const { ctl, states } = control()
    expect(await drive(ctl.run('f', mode))).toBe(true)
    expect(states.f.error).toBeNull()
    const sent = await startPosts()
    expect(sent).toHaveLength(1)
    expect((sent[0].body as { command_request_id: string }).command_request_id).toMatch(SERVER_V4)
    // Nothing of the click is left behind: the next one is a command of its own.
    expect(await drive(ctl.run('f', mode))).toBe(true)
    expect(new Set((await startPosts()).map(r => (r.body as { command_request_id: string }).command_request_id)).size).toBe(2)
  })

  it('Canvas copies that fill the storage make way for the record of the click, and an unsaved edit stays', async () => {
    localStorage.setItem('flowgate.pending.draft:["kim","p","g"]', 'unsaved')
    fillStorage('flowgate.pending.canvas:["kim","p","old"]')
    let recorded: string | null = null
    apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
      recorded = localStorage.getItem(runCommandKey(owner))
      return created(request.body as { command_request_id: string })
    })
    const { ctl } = control()
    expect(await drive(ctl.run('f', 'next'))).toBe(true)
    expect(recorded).not.toBeNull()
    expect(Object.keys(localStorage)).toEqual(['flowgate.pending.draft:["kim","p","g"]'])
  })

  it('a storage that refuses every call does not stop the click', async () => {
    const denied = () => { throw new DOMException('denied', 'SecurityError') }
    const storage: CommandStorage = { getItem: denied, setItem: denied, removeItem: denied, get length(): number { return denied() }, key: denied }
    const lock = createRunCommandLock({ storage: () => storage, indexedDb: null })
    const { ctl, states } = control({ commandStore: createRunCommandStore({ storage: () => storage, lock }) })
    expect(await drive(ctl.run('f', 'next'))).toBe(true)
    expect(states.f.error).toBeNull()
    expect(await startPosts()).toHaveLength(1)
  })

  it('no answer at start stays unconfirmed, not client_error; the record is kept and looked up again', async () => {
    apiFake.on('POST /api/v1/flows/:flowId/runs', networkError())
    const { ctl, states } = control({ commandStore: createRunCommandStore({ storage: () => localStorage }) })
    expect(await drive(ctl.run('f', 'next'), 1_000)).toBe(false)
    expect(states.f.error).toMatchObject({ stage: 'start', outcome: 'unconfirmed', code: 'run_server_no_answer', transport: 'no_response' })
    expect(states.f.error?.errorName).toBeUndefined() // a transport error is not a client failure
    const record = JSON.parse(localStorage.getItem(runCommandKey(owner))!)
    expect(record.state).toBe('unconfirmed')
    const lookups = async () => {
      await settle()
      return apiFake.requests.filter(r => r.method === 'GET' && r.path.includes('/commands/')).length
    }
    const before = await lookups()
    await clock.advance(STALE_AFTER_MS)
    expect(await lookups()).toBeGreaterThan(before)
    const ids = (await startPosts()).map(r => (r.body as { command_request_id: string }).command_request_id)
    expect(ids.length).toBeGreaterThan(1)
    expect(new Set(ids).size).toBe(1) // every further try is the same command
    ctl.clear()
    await recover()
  })

  it('every new code exists in ko, en and ja with one key set and a non-empty reason, and the existing counts hold', () => {
    const tables = [ko, en, ja].map(m => m.designer.top.run_errors as Record<string, string>)
    expect(Object.keys(tables[1]).sort()).toEqual(Object.keys(tables[0]).sort())
    expect(Object.keys(tables[2]).sort()).toEqual(Object.keys(tables[0]).sort())
    for (const code of NEW_CODES) for (const table of tables) {
      expect(typeof table[code]).toBe('string'); expect(table[code].trim().length).toBeGreaterThan(0)
      expect(code.startsWith('blocked_')).toBe(false)
    }
    expect(Object.keys(tables[0]).filter(k => k.startsWith('blocked_') || ['graph_revision_migration_blocked', 'graph_node_protected', 'graph_node_key_reused'].includes(k))).toHaveLength(12)
    for (const m of [ko, en, ja]) expect(Object.keys(m.designer.top.run_command_recovery)).toHaveLength(1)
    for (const locale of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = locale
      for (const code of NEW_CODES) {
        const text = words({ kind: 'run', code, status: null, message: '', approval: null, refusal: null, seq: 1, stage: 'prepare', action: 'start', mode: 'next', outcome: 'failed' })
        expect(text).toContain(({ ko, en, ja })[locale].designer.top.run_errors[code])
        expect(text).not.toContain('gui.designer.top.')
      }
    }
    i18n.global.locale.value = 'ko'
  })

  it.each([
    ['server code', new AiRequestError('private message', 'ai_roles_unavailable', []), 'ai_roles_unavailable', null],
    ['no code', new AiRequestError('private message', null, []), null, null],
    ['status', Object.assign(new Error('private'), { code: 'internal_error', status: 500 }), 'internal_error', 500],
    ['unsafe code', Object.assign(new Error('private'), { code: 'Bearer ***', status: 401 }), null, 401],
  ] as const)('%s: a thrown AI role check is ai_setup_check_failed at before_prepare with the safe cause shown', async (_n, thrown, cause, status) => {
    const { ctl, states, diagnose } = control({ beforePrepare: vi.fn(async () => { throw thrown }), commandStore: createRunCommandStore({ storage: () => localStorage }) })
    expect(await drive(ctl.run('f', 'all'))).toBe(false)
    expect(states.f.error).toMatchObject({ code: 'ai_setup_check_failed', stage: 'before_prepare', status, causeCode: cause, message: '' })
    expect(diagnose.mock.calls.at(-1)![0]).toMatchObject({ code: 'ai_setup_check_failed', stage: 'before_prepare', causeCode: cause })
    expect(words(states.f.error)).toContain(ko.designer.top.run_errors.ai_setup_check_failed)
    expect(JSON.stringify(states.f.error)).not.toMatch(/private|secret/)
    expect(await startPosts()).toHaveLength(0)
  })

  it('a cancelled beforePrepare stays silent and starts nothing', async () => {
    const { ctl, states } = control({ beforePrepare: vi.fn(async () => false) })
    expect(await drive(ctl.run('f', 'next'))).toBe(false)
    expect(states.f.error).toBeNull()
    expect(await startPosts()).toHaveLength(0)
  })

  it('diagnostics are mirrored to sessionStorage, restored on reload, bounded to the limit, and a failed command is still reported', async () => {
    vi.resetModules()
    const first = await import('@/features/designer/center/run/runFailureDiagnostic')
    const make = (i: number) => ({ publicationId: `p${i}`, scope: 's', seq: i, localRequestId: null, serverRequestId: null, action: 'start', stage: 'prepare', mode: 'next', projectId: 'p', flowId: 'f', targetRunId: null, baselineRunId: null, status: null, code: 'client_error', outcome: 'failed', observation: null, errorName: 'TypeError' })
    for (let i = 1; i <= RUN_FAILURE_DIAGNOSTICS_LIMIT + 5; i++) first.recordRunFailureDiagnostic(make(i))
    expect(JSON.parse(sessionStorage.getItem(RUN_FAILURE_DIAGNOSTICS_KEY)!)).toHaveLength(RUN_FAILURE_DIAGNOSTICS_LIMIT)
    vi.resetModules()
    const reloaded = await import('@/features/designer/center/run/runFailureDiagnostic')
    const restored = reloaded.recentRunFailureDiagnostics()
    expect(restored).toHaveLength(RUN_FAILURE_DIAGNOSTICS_LIMIT)
    expect(restored[0].seq).toBe(RUN_FAILURE_DIAGNOSTICS_LIMIT + 5 - RUN_FAILURE_DIAGNOSTICS_LIMIT + 1)
    expect(restored.at(-1)).toMatchObject({ seq: RUN_FAILURE_DIAGNOSTICS_LIMIT + 5, stage: 'prepare', code: 'client_error', errorName: 'TypeError' })
    expect(restored.every(r => !('message' in r))).toBe(true)
    expect(() => reloaded.recordRunFailureDiagnostic(make(99))).not.toThrow()
    // A command whose identity cannot be made still fails normally and is reported.
    const failing = createRunCommandStore({ storage: () => localStorage, uuid: () => { throw new TypeError('x') } })
    const { ctl, states } = control({ commandStore: failing, diagnose: undefined })
    expect(await drive(ctl.run('f', 'next'))).toBe(false)
    expect(states.f.error).toMatchObject({ code: 'client_error', stage: 'prepare' })
    expect(reloaded.recentRunFailureDiagnostics().at(-1)?.seq).toBe(99)
  })

  it('the console accessor returns copies only', async () => {
    const { ctl } = control({ commandStore: createRunCommandStore({ storage: () => localStorage, uuid: () => { throw new TypeError('x') } }) })
    await drive(ctl.run('f', 'next'))
    const accessor = (globalThis as any).__flowgateRunDiagnostics as () => RunFailureDiagnostic[]
    expect(typeof accessor).toBe('function')
    const before = JSON.stringify(recentRunFailureDiagnostics())
    const copy = accessor() as any[]
    copy.length = 0
    const again = accessor() as any[]
    expect(again.length).toBeGreaterThan(0)
    again[again.length - 1].code = 'tampered'
    expect(JSON.stringify(recentRunFailureDiagnostics())).toBe(before)
    expect(Object.getOwnPropertyDescriptor(globalThis, '__flowgateRunDiagnostics')?.writable).toBe(false)
  })
})
