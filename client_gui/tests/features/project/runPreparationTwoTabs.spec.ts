// Two tabs of one Flow race for the run command while a start answer is lost. Orphaned command identities hold every
// command until the server resolves them, and a frozen tab cannot send after another tab took over the lease.
// The server: the same id replays; a new id is a new command on an idle run; a new command on a running run is refused.
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { reactive, watch } from 'vue'
import { apiFake, type Reply, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { fakeClock, scheduleOnFakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { HOLD_MAX_MS } from '@shared/connectionGate'
import { connectionLost } from '@shared/connectionStatus'
import { startFlowRun, fetchCurrentFlowRun, pauseFlowRun, resumeFlowRun, stopFlowRun, lookupFlowRunCommand, voidFlowRunCommand } from '@/features/project/flowRunApi'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { createFlowRunControl, createFlowRunState, ORPHAN_RECHECK_MAX_MS, ORPHAN_RECHECK_MS, type FlowRunState, type FlowRunControlDeps } from '@/features/designer/center/run/flowRunControl'
import { createRunCommandStore, runCommandKey, runCommandOrphanKey, STALE_AFTER_MS, type CommandStorage } from '@/features/designer/center/run/runCommandStore'
import { createRunCommandLock, RUN_COMMAND_LOCK_PREFIX } from '@/features/designer/center/run/runCommandLock'
import { runErrorText } from '@/features/designer/shell/runFailureToast'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import ko from '@/app/i18n/ko'

registerAppMessages(i18n)
i18n.global.locale.value = 'ko'
const words = (e: any) => runErrorText(e, (k, v) => v ? i18n.global.t(k, v) : i18n.global.t(k), k => i18n.global.te(k))

const owner = { username: 'kim', projectId: 'p', flowId: 'f' }
const RUNS = '/api/v1/flows/f/runs'
const X = '12345678-1234-4567-89ab-123456789abc'
const Y = '12345678-1234-4567-89ab-123456789abd'
const LEASE_MS = 6_000
const STEP_MS = 50

type Accepted = { run_id: string; command_seq: number; mode: string; cause: string }
const rawRun = (status = 'idle', seq = 0) => ({ run_id: 'run_1', flow_id: 'f', status, last_event_seq: seq, idle_reason: status === 'idle' ? 'step_done' : null })
const envelope = (code: string) => ({ ok: false, error: { code, message: 'private' } })
const created = (body: { command_request_id: string }) => apiFake.ok({ run: rawRun('idle', 1),
  command: { command_request_id: body.command_request_id, run_id: 'run_1', command_seq: 1, replayed: false } }, 201)

let clock: FakeClock

async function drive<T>(work: Promise<T>): Promise<T> {
  const box: { result?: { ok: T } | { error: unknown } } = {}
  void work.then((ok) => { box.result = { ok } }, (error: unknown) => { box.result = { error } })
  for (let i = 0; i < 1000 && !box.result; i += 1) { await settle(); if (!box.result) await clock.advance(STEP_MS) }
  if (!box.result) throw new Error('drive: the work did not finish')
  if ('error' in box.result) throw box.result.error
  return box.result.ok
}

/** Runs the fake clock in steps until the condition holds (the answer may wait for retries or a probe). */
const advanceUntil = (condition: () => boolean) => waitUntil(async () => {
  await clock.advance(STEP_MS)
  return condition()
}, 1000)

async function recover() { for (let i = 0; i < 10 && connectionLost.value; i += 1) await clock.advance(HOLD_MAX_MS) }
async function startPosts(): Promise<RecordedRequest[]> { await settle(); return apiFake.requests.filter(r => r.method === 'POST' && r.path === RUNS) }

function source() {
  return createServerFlowGraphSource({ loadFlowCanvas: vi.fn(), saveFlowCanvasLayout: vi.fn(),
    loadFlowRun: fetchCurrentFlowRun, startFlowRun, pauseFlowRun, stopFlowRun, resumeFlowRun, lookupFlowRunCommand, voidFlowRunCommand })
}
function control(extra: Partial<FlowRunControlDeps> = {}, run: any = null) {
  const states = reactive<Record<string, FlowRunState>>({ f: { ...createFlowRunState(), readState: 'read', run } })
  const deps: FlowRunControlDeps = { source: source(), projectId: () => 'p', isOpen: () => true, username: () => 'kim',
    prepare: vi.fn(async () => true), diagnose: () => {}, refresh: () => {}, ...extra }
  const ctl = createFlowRunControl(deps, states)
  onTestFinished(() => ctl.clear())
  return { states, ctl }
}

// --- the storage model --------------------------------------------------------------------------------------------
function sharedStorage(lag: number) {
  const log: { at: number; tab: string; key: string; value: string | null }[] = []
  const write = (tab: string, key: string, value: string | null) => { log.push({ at: Date.now(), tab, key, value }) }
  const view = (tab: string): CommandStorage => ({
    getItem(key) {
      for (let i = log.length - 1; i >= 0; i--) {
        const e = log[i]
        if (e.key === key && (e.tab === tab || e.at <= Date.now() - lag)) return e.value
      }
      return null
    },
    setItem: (key, value) => write(tab, key, String(value)),
    removeItem: (key) => write(tab, key, null),
    get length() { return visible(tab).length },
    key(index) { return visible(tab)[index] ?? null },
  })
  const keys = () => [...new Set(log.map(e => e.key))]
  const visible = (tab: string) => keys().filter(k => view(tab).getItem(k) !== null)
  const truth = (key: string) => { for (let i = log.length - 1; i >= 0; i--) if (log[i].key === key) return log[i].value; return null }
  return { view, truth, truthKeys: () => keys().filter(k => truth(k) !== null) }
}

/** IndexedDB-like lease backend for the model: atomic steps that commit after a random 0..300 ms (fake timers). */
function atomicLeaseBackend(random: () => number) {
  const values = new Map<string, { owner: string; until: number }>()
  return {
    atomic: true, kind: 'model-idb',
    async update<T>(key: string, decide: (c: { owner: string; until: number } | null) => { next?: { owner: string; until: number } | null; result: T }) {
      const d = Math.floor(random() * 300)
      if (d) await new Promise(r => scheduleOnFakeClock(r, d))
      const out = decide(values.get(key) ?? null)
      if (out.next === null) values.delete(key)
      else if (out.next) values.set(key, { ...out.next })
      return out.result
    },
  }
}
function seeded(seed: number) { return () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff } }

async function raceOnce(o: { scenario: 1 | 2; lag: number; offset: number; lose: 'first' | 'second'; backend: 'storage' | 'atomic' }) {
  const shared = sharedStorage(o.lag)
  const registry = new Map<string, Accepted | 'void'>()
  let run: { status: string; seq: number } | null = o.scenario === 2 ? { status: 'idle', seq: 5 } : null
  let events = 0, posted = 0, ids = 0, phase: 'click' | 'f5' = 'click'
  let inside = 0, overlap = 0
  const resent: string[] = []
  apiFake.on('GET /api/v1/flows/:flowId/runs/current', () => apiFake.ok({ run: run ? rawRun(run.status, run.seq) : null }))
  apiFake.on('GET /api/v1/flows/:flowId/runs/commands/:commandRequestId', (request) => {
    const row = registry.get(request.path.split('/').pop()!)
    return apiFake.ok(row === 'void' ? { found: false, voided: true } : row ? { found: true, ...row } : { found: false })
  })
  const answerPost = (cid: string, mode: string, index: number): Reply => {
    const existing = registry.get(cid)
    let answer: Reply
    if (existing && existing !== 'void') answer = apiFake.ok({ run: rawRun(run!.status, run!.seq), command: { command_request_id: cid, ...existing, replayed: true } }, 201)
    else if (run && run.status !== 'idle') answer = httpError(409, envelope('run_already_active'))
    else {
      events++
      const row = { run_id: 'run_1', command_seq: (run?.seq ?? 0) + 1, mode, cause: run ? 'user_command' : 'user_start' }
      registry.set(cid, row)
      run = { status: 'running', seq: row.command_seq }
      answer = apiFake.ok({ run: rawRun('running', run.seq), command: { command_request_id: cid, ...row, replayed: false } }, 201)
    }
    return (o.lose === 'first' && index === 1) || (o.lose === 'second' && index === 2) ? networkError() : answer
  }
  apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
    const body = request.body as { command_request_id: string; mode: string }
    if (phase === 'f5') resent.push(body.command_request_id)
    const index = ++posted
    const gate = apiFake.hold()
    scheduleOnFakeClock(() => gate.release(answerPost(body.command_request_id, body.mode, index)), 5)
    return gate.reply
  })
  const confirmed = new Set<string>()
  const atomic = atomicLeaseBackend(seeded(o.lag * 1000 + o.offset * 10 + (o.lose === 'first' ? 1 : 2) + o.scenario * 7))
  const tabs = (['A', 'B'] as const).map(name => {
    const mk = () => {
      const states = reactive<Record<string, FlowRunState>>({ f: { ...createFlowRunState(), readState: 'read', run: run ? { runId: 'run_1', status: run.status, lastEventSeq: run.seq, openNodeKeys: [] } as any : null } })
      const base = createRunCommandLock(o.backend === 'atomic' ? { backend: atomic } : { storage: () => shared.view(name), indexedDb: null })
      // Probe: how many tabs are inside the lock body at once (what the lease is meant to keep at one).
      const lock = <T,>(key: string, body: (fence?: () => Promise<void>) => Promise<T>) => base(key, async (fence) => {
        inside++; if (inside > 1) overlap++
        try { return await body(fence) } finally { inside-- }
      })
      const store = createRunCommandStore({ storage: () => shared.view(name), now: Date.now,
        uuid: () => `12345678-1234-4567-89ab-${String(++ids).padStart(12, '0')}`, lock })
      const ctl = createFlowRunControl({ source: source(), projectId: () => 'p', isOpen: () => true, username: () => 'kim',
        commandStore: store, prepare: vi.fn(async () => true), refresh: () => {}, diagnose: () => {} }, states)
      const stop = watch(() => states.f?.confirmedCommand, c => { if (c) confirmed.add(c.commandRequestId) }, { flush: 'sync' })
      return { states, ctl, stop }
    }
    return { name, current: mk(), mk }
  })
  const clicks = [tabs[0].current.ctl.run('f', 'next')]
  if (o.offset) await clock.advance(o.offset)
  clicks.push(tabs[1].current.ctl.run('f', 'next'))
  await clock.advance(20_000)
  await drive(Promise.all(clicks))
  // F5 on both tabs: new instances read the run and only look up.
  phase = 'f5'
  for (const t of tabs) { t.current.stop(); t.current.ctl.clear(); t.current = t.mk(); t.current.ctl.read('f') }
  await clock.advance(30_000)
  await settle()
  const accepted = [...registry.entries()].filter(([, v]) => v !== 'void').map(([k]) => k)
  const stored = new Set<string>()
  const primary = shared.truth(runCommandKey(owner)); if (primary) stored.add(JSON.parse(primary).commandRequestId)
  // The journal: one key per identity (runCommandOrphanKey is the prefix).
  for (const key of shared.truthKeys()) if (key.startsWith(runCommandOrphanKey(owner))) stored.add(key.slice(runCommandOrphanKey(owner).length))
  const lost = accepted.filter(cid => !confirmed.has(cid) && !stored.has(cid))
  const violations = {
    a: lost.length > 0,                                                  // an accepted id traced nowhere
    b: accepted.some(cid => !confirmed.has(cid)) || resent.length > 0,   // F5 did not settle it by lookup (or resent)
    c: !(registry.size === events && events === 1),                     // registry rows = user_start/user_command = 1 click effect
    d: events > 1,                                                       // an extra step / attempt
    e: events > 1,                                                       // model: accepted server commands stand for Git effects
  }
  for (const t of tabs) { t.current.stop(); t.current.ctl.clear() }
  return { ...o, overlap, accepted, confirmed: [...confirmed], stored: [...stored], lost, resent, events, violations }
}

async function raceMatrix(backend: 'storage' | 'atomic', lags: number[]) {
  const results = []
  for (const scenario of [1, 2] as const) for (const lag of lags) for (const offset of [0, 1, 10, 30]) for (const lose of ['first', 'second'] as const) {
    localStorage.clear()
    results.push(await raceOnce({ scenario, lag, offset, lose, backend }))
  }
  const count = (k: keyof (typeof results)[number]['violations']) => results.filter(r => r.violations[k]).length
  const overlapByLag = Object.fromEntries(lags.map(lag => [lag, results.filter(r => r.lag === lag && r.overlap > 0).length]))
  return { backend, runs: results.length, lock: typeof createRunCommandLock === 'function', a: count('a'), b: count('b'), c: count('c'), d: count('d'), e: count('e'),
    violating: results.filter(r => Object.values(r.violations).some(Boolean)).length, overlapByLag }
}

beforeEach(() => {
  clock = fakeClock()
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  apiFake.on('POST /api/v1/flows/:flowId/runs', request => created(request.body as { command_request_id: string }))
})

describe('two tabs, one lost start answer, both reload', () => {
  it('a storage-backed lease with lags beyond its settle window keeps every violation count at zero', async () => {
    const summary = await raceMatrix('storage', [0, 5, 20, 50, 200, 500, 1000])
    expect(summary.lock).toBe(true)
    expect(summary.violating).toBe(0)
  })

  it('an atomic lease with step delays keeps every violation count at zero and never overlaps two bodies', async () => {
    const summary = await raceMatrix('atomic', [0, 50, 200, 1000])
    expect(summary.violating).toBe(0)
    expect(Object.values(summary.overlapByLag).every(n => n === 0)).toBe(true)
  })

  it('another tab replacing our record keeps our id journaled, and a reload confirms it without a resend', async () => {
    const registry = new Map<string, Accepted>()
    let phase = 'click'
    const resent: string[] = []
    apiFake.on('GET /api/v1/flows/:flowId/runs/current', apiFake.ok({ run: rawRun('running', 1) }))
    apiFake.on('GET /api/v1/flows/:flowId/runs/commands/:commandRequestId', (request) => {
      const row = registry.get(request.path.split('/').pop()!)
      return apiFake.ok(row ? { found: true, ...row } : { found: false })
    })
    apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
      const body = request.body as { command_request_id: string }
      if (phase === 'f5') resent.push(body.command_request_id)
      registry.set(body.command_request_id, { run_id: 'run_1', command_seq: 1, mode: 'step', cause: 'user_start' })
      // Another tab's record replaces ours while the answer is on the way; then the answer is lost.
      localStorage.setItem(runCommandKey(owner), JSON.stringify({ v: 1, commandRequestId: Y, ...owner, mode: 'step', createdAt: Date.now(), attempts: 1, state: 'sending' }))
      return networkError()
    })
    const store = () => createRunCommandStore({ storage: () => localStorage, uuid: () => X, lock: async (_k, body) => body() })
    const a = control({ commandStore: store() })
    expect(await drive(a.ctl.run('f', 'next'))).toBe(false)
    expect(a.states.f.error).toMatchObject({ outcome: 'unconfirmed', commandRequestId: X })
    expect(JSON.parse(localStorage.getItem(runCommandOrphanKey(owner) + X)!)).toMatchObject({ commandRequestId: X, mode: 'step' })
    expect(JSON.parse(localStorage.getItem(runCommandKey(owner))!).commandRequestId).toBe(Y)
    a.ctl.clear()
    phase = 'f5'
    const f5 = control({ commandStore: store() })
    const confirmed: string[] = []
    watch(() => f5.states.f?.confirmedCommand, c => { if (c) confirmed.push(c.commandRequestId) }, { flush: 'sync' })
    f5.ctl.read('f')
    await advanceUntil(() => confirmed.includes(X))
    expect(confirmed).toContain(X)
    expect(resent).toEqual([])
    expect(localStorage.getItem(runCommandOrphanKey(owner) + X)).toBeNull()
    expect(JSON.parse(localStorage.getItem(runCommandKey(owner))!).commandRequestId).toBe(Y)
    f5.ctl.clear()
    await recover()
  })
})

describe('no new identity around an unresolved one; the execution boundary', () => {
  const journal = (cid: string, createdAt = Date.now()) => localStorage.setItem(runCommandOrphanKey(owner) + cid, JSON.stringify({ commandRequestId: cid, mode: 'step', createdAt }))
  const lookups = async (cid: string) => { await settle(); return apiFake.requests.filter(r => r.method === 'GET' && r.path.endsWith(`/commands/${cid}`)).length }

  it.each([
    ['not_found', apiFake.ok({ found: false }), 'unconfirmed'],
    ['failed (5xx)', httpError(503, {}), 'unconfirmed'],
    ['failed (no answer)', networkError(), 'unconfirmed'],
    ['legacy (404 without envelope)', httpError(404, 'Not Found'), 'legacy'],
  ] as const)('an unresolved orphan with an empty primary record (%s) blocks every start, shows recovery and is looked up again', async (_name, answer, key) => {
    journal(X)
    let accepted = false
    apiFake.on('GET /api/v1/flows/:flowId/runs/current', apiFake.ok({ run: rawRun('idle', 3) }))
    apiFake.on('GET /api/v1/flows/:flowId/runs/commands/:commandRequestId', (request) => {
      if (!request.path.endsWith(`/commands/${X}`)) return apiFake.ok({ found: false })
      return accepted ? apiFake.ok({ found: true, run_id: 'run_1', command_seq: 4, mode: 'step', cause: 'user_command' }) : answer
    })
    const mk = () => control({ commandStore: createRunCommandStore({ storage: () => localStorage, lock: async (_k, body) => body() }) },
      { runId: 'run_1', status: 'idle', lastEventSeq: 3, openNodeKeys: [] })
    const tab = mk()
    for (const mode of ['next', 'all', 'next'] as const) {
      expect(await drive(tab.ctl.run('f', mode))).toBe(false)
      expect(await startPosts()).toHaveLength(0)
      expect(tab.states.f.commandRecovery?.key).toBe(key)
      expect(tab.states.f.error).toMatchObject({ stage: 'command_lookup', outcome: 'unconfirmed', commandRequestId: X })
    }
    expect(localStorage.getItem(runCommandOrphanKey(owner) + X)).not.toBeNull()
    const before = await lookups(X)
    await clock.advance(ORPHAN_RECHECK_MS)
    await advanceUntil(() => apiFake.requests.filter(r => r.method === 'GET' && r.path.endsWith(`/commands/${X}`)).length > before)
    expect(await lookups(X)).toBeGreaterThan(before) // periodic re-lookup
    expect(await startPosts()).toHaveLength(0)
    // F5 while still unresolved: lookup only, the identity stays, still no start.
    tab.ctl.clear()
    const f5 = mk()
    f5.ctl.read('f')
    await advanceUntil(() => f5.states.f.commandRecovery?.key === key)
    expect(f5.states.f.commandRecovery?.key).toBe(key)
    expect(await drive(f5.ctl.run('f', 'next'))).toBe(false)
    expect(await startPosts()).toHaveLength(0)
    expect(localStorage.getItem(runCommandOrphanKey(owner) + X)).not.toBeNull()
    // Late acceptance: the next periodic lookup finds X -> confirmed, journal entry dropped; only now may a new id go.
    accepted = true
    const confirmed: string[] = []
    watch(() => f5.states.f?.confirmedCommand, c => { if (c) confirmed.push(c.commandRequestId) }, { flush: 'sync' })
    await clock.advance(ORPHAN_RECHECK_MAX_MS)
    await settle()
    expect(confirmed).toContain(X)
    expect(localStorage.getItem(runCommandOrphanKey(owner) + X)).toBeNull()
    expect(await drive(f5.ctl.run('f', 'next'))).toBe(true)
    const [sent] = await startPosts()
    expect(await startPosts()).toHaveLength(1)
    expect((sent.body as { command_request_id: string }).command_request_id).not.toBe(X)
    f5.ctl.clear()
    await recover()
  })

  it('a stale unresolved orphan offers void; the explicit void resolves it, and only then a new id is sent', async () => {
    journal(X, Date.now() - STALE_AFTER_MS - 60_000)
    let voided = false
    apiFake.on('GET /api/v1/flows/:flowId/runs/current', apiFake.ok({ run: rawRun('idle', 3) }))
    apiFake.on('GET /api/v1/flows/:flowId/runs/commands/:commandRequestId', (request) =>
      apiFake.ok(voided && request.path.endsWith(`/commands/${X}`) ? { found: false, voided: true } : { found: false }))
    apiFake.on('POST /api/v1/flows/:flowId/runs/commands/:commandRequestId/void', () => {
      voided = true
      return apiFake.ok({ found: false, voided: true })
    })
    const tab = control({ commandStore: createRunCommandStore({ storage: () => localStorage, lock: async (_k, body) => body() }) },
      { runId: 'run_1', status: 'idle', lastEventSeq: 3, openNodeKeys: [] })
    expect(await drive(tab.ctl.run('f', 'next'))).toBe(false)
    expect(await startPosts()).toHaveLength(0)
    expect(tab.states.f.commandRecovery?.key).toBe('stale')
    expect(tab.states.f.commandRecovery?.voidPrevious).toBeTypeOf('function')
    await tab.states.f.commandRecovery!.voidPrevious!()
    await settle()
    expect(apiFake.requests.some(r => r.method === 'POST' && r.path.endsWith(`/commands/${X}/void`))).toBe(true)
    expect(localStorage.getItem(runCommandOrphanKey(owner) + X)).toBeNull()
    expect(await drive(tab.ctl.run('f', 'next'))).toBe(true)
    expect(await startPosts()).toHaveLength(1)
    tab.ctl.clear()
  })

  it('two controls without Web Locks serialize through the cross-tab lease and keep both ids', async () => {
    expect((globalThis.navigator as { locks?: unknown }).locks).toBeUndefined()
    let inFlight = 0, maxInFlight = 0
    const seen: { journaled: boolean; leased: boolean }[] = []
    apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
      const body = request.body as { command_request_id: string }
      inFlight++; maxInFlight = Math.max(maxInFlight, inFlight)
      seen.push({ journaled: localStorage.getItem(runCommandOrphanKey(owner) + body.command_request_id) !== null,
        leased: Object.keys(localStorage).some(k => k.startsWith(RUN_COMMAND_LOCK_PREFIX)) })
      const gate = apiFake.hold()
      scheduleOnFakeClock(() => { inFlight--; gate.release(created(body)) }, 400)
      return gate.reply
    })
    // Default wiring: no commandStore injected.
    const a = control({}, null), b = control({}, null)
    const clicks = [a.ctl.run('f', 'next'), b.ctl.run('f', 'next')]
    await clock.advance(10_000)
    expect(await drive(Promise.all(clicks))).toEqual([true, true])
    expect(maxInFlight).toBe(1) // the second command waited for the first tab's lease
    const sent = (await startPosts()).map(r => (r.body as { command_request_id: string }).command_request_id)
    expect(new Set(sent).size).toBe(2)
    expect(seen).toHaveLength(2)
    expect(seen.every(s => s.journaled && s.leased)).toBe(true)
    expect(Object.keys(localStorage).filter(k => k.startsWith('flowgate.runCommand'))).toEqual([])
    a.ctl.clear(); b.ctl.clear()
  })

  it('a tab frozen past its lease is taken over and sends, and the resumed tab never sends', async () => {
    apiFake.on('GET /api/v1/flows/:flowId/runs/current', () => apiFake.ok({ run: apiFake.requests.some(r => r.method === 'POST' && r.path === RUNS) ? rawRun('idle', 1) : null }))
    const values = new Map<string, { owner: string; until: number }>()
    const backend = { atomic: true, kind: 'model-idb', async update(key: string, decide: (c: any) => any) {
      const out = decide(values.get(key) ?? null)
      if (out.next === null) values.delete(key); else if (out.next) values.set(key, { ...out.next })
      return out.result
    } }
    let resumeModal: (v: boolean) => void = () => {}
    const frozen = createRunCommandLock({ backend, leaseMs: LEASE_MS, every: () => () => {}, token: () => 'A' }) // heartbeat never runs
    const live = createRunCommandLock({ backend, leaseMs: LEASE_MS, token: () => 'B' })
    const storeA = createRunCommandStore({ storage: () => localStorage, lock: frozen })
    const storeB = createRunCommandStore({ storage: () => localStorage, lock: live })
    const a = control({ commandStore: storeA, beforePrepare: () => new Promise<boolean>(r => { resumeModal = r }) }, null)
    const b = control({ commandStore: storeB }, null)
    const clickA = a.ctl.run('f', 'next')
    await clock.advance(100)
    const clickB = b.ctl.run('f', 'next')
    await clock.advance(LEASE_MS + 500) // A's lease ran out with no heartbeat; B took over and sent
    expect(await startPosts()).toHaveLength(1)
    resumeModal(true) // A's modal answers now
    await clock.advance(5_000)
    expect(await drive(clickB)).toBe(true)
    expect(await drive(clickA)).toBe(false)
    expect(a.states.f.error).toMatchObject({ code: 'run_command_busy', stage: 'before_prepare', outcome: 'failed' })
    expect(words(a.states.f.error)).toContain(ko.designer.top.run_errors.run_command_busy)
    expect(await startPosts()).toHaveLength(1)
    a.ctl.clear(); b.ctl.clear()
  })
})
