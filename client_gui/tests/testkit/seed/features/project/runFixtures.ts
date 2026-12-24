// Server model, tab harness and session helpers for the run command recovery specs.
import { reactive, watch } from 'vue'
import { vi } from 'vitest'
import { getRetryDelayMs } from '@shared/api'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { locationFake } from '@testkit/browser/locationFake'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import {
  fetchCurrentFlowRun, lookupFlowRunCommand, pauseFlowRun, resumeFlowRun, startFlowRun, stopFlowRun, voidFlowRunCommand, type RunStartReport,
} from '@/features/project/flowRunApi'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { createFlowRunControl, createFlowRunState, RUN_ANSWER_LIMIT_MS, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { createRunCommandStore, runCommandKey, type CommandStorage, type RunCommandRecord } from '@/features/designer/center/run/runCommandStore'
import { createRunResultWatch } from '@/features/ai/runResult/runResultWatch'

export const X = '12345678-1234-4567-89ab-123456789abc'
export const Y = '12345678-1234-4567-89ab-123456789abd'
export const Z = '12345678-1234-4567-89ab-123456789abe'
export const owner = { username: 'kim', projectId: 'p', flowId: 'f' }
export const LOOKUP_ROUTE = 'GET /api/v1/flows/:flowId/runs/commands/:cid'
export const VOID_ROUTE = 'POST /api/v1/flows/:flowId/runs/commands/:cid/void'

/** Total time the shared GET retries wait (they re-send on 502 to 504); call it with Math.random fixed to zero. */
export function getRetryWaitMs(): number {
  return [0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0)
}

/** A refusal in the server's error envelope. */
export const refused = (status: number, code = 'rejected') => httpError(status, { ok: false, error: { code, message: 'private' } })
/** A refusal without the envelope: the route is missing on an old server. */
export const bareRefusal = (status: number) => httpError(status, { detail: 'Not Found' })

/** A signed-in session whose refresh is refused, so a 401 from the server ends in a refresh failure, not a re-send. */
export function expiredSession(): void {
  locationFake()
  signedIn({ refreshToken: 'refresh-1' })
  apiFake.on('POST /auth/refresh', httpError(401, { detail: 'Token has expired' }))
}

/** A command storage that reads normally and refuses every write, as a full quota does. */
export function quotaStorage(): CommandStorage {
  return {
    getItem: (key) => localStorage.getItem(key),
    setItem: () => { throw new Error('quota') },
    removeItem: (key) => localStorage.removeItem(key),
    get length() { return localStorage.length },
    key: (index) => localStorage.key(index),
  }
}

export type Entry = { run_id: string; command_seq: number; mode: string; cause: string } | 'void'

const rawRun = (seq = 0) => ({ run_id: 'run_1', flow_id: 'f', status: 'idle', last_event_seq: seq, idle_reason: 'completed' })
const cidOf = (request: { path: string }, back = 0): string => request.path.split('/').at(-1 - back) ?? ''

/** The server side: a registry of accepted identities, the start / lookup / void / control routes, and the records. */
export function createModel(clock: FakeClock) {
  const registry = new Map<string, Entry>()
  const sent: string[] = [], arrived: string[] = [], generated: string[] = []
  // Whether the pending record was already stored when each start reached the server.
  const durable: boolean[] = []
  const tabs: Array<() => void> = []
  let nextId = 0, events = 0
  const state = {
    delivery: true,
    response: 'ok' as number | 'ok' | 'timeout' | 'unreadable',
    legacy: false,
    lookup: 'ok' as 'ok' | 'failed' | 'not_found',
    voidFailure: false,
    currentSeq: 0,
    currentStatus: null as number | null,
    startCode: 'rejected',
    beforeAnswer: null as null | ((cid: string) => void),
  }
  const store = (storage: CommandStorage = localStorage) => createRunCommandStore({
    storage: () => storage,
    now: Date.now,
    uuid: () => {
      let cid = [X, Y, Z][nextId++]
      while (cid && registry.has(cid)) cid = [X, Y, Z][nextId++]
      if (!cid) throw new Error('unexpected extra identity')
      generated.push(cid)
      return cid
    },
  })
  function accept(cid: string, mode = 'step'): Entry {
    if (!registry.has(cid)) {
      events++
      registry.set(cid, { run_id: 'run_1', command_seq: events * 10, mode, cause: events === 1 ? 'user_start' : 'user_command' })
    }
    return registry.get(cid)!
  }

  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  apiFake.on('GET /api/v1/flows/:flowId/runs/current', () => (state.currentStatus === null
    ? apiFake.ok({ run: rawRun(state.currentSeq) }) : refused(state.currentStatus)))
  apiFake.on(LOOKUP_ROUTE, (request) => {
    if (state.legacy) return bareRefusal(404)
    if (state.lookup === 'failed') return refused(503)
    const row = state.lookup === 'not_found' ? undefined : registry.get(cidOf(request))
    return apiFake.ok(row === 'void' ? { found: false, voided: true } : row ? { found: true, ...row } : { found: false })
  })
  apiFake.on(VOID_ROUTE, (request) => {
    if (state.legacy) return bareRefusal(405)
    if (state.voidFailure) return refused(503)
    const cid = cidOf(request, 1)
    const row = registry.get(cid)
    if (row && row !== 'void') return apiFake.ok({ voided: false, found: true, ...row })
    registry.set(cid, 'void')
    return apiFake.ok({ voided: true })
  })
  apiFake.on('POST /api/v1/flows/:flowId/runs', (request) => {
    const body = request.body as { command_request_id: string; mode: string }
    const cid = body.command_request_id
    sent.push(cid)
    const text = localStorage.getItem(runCommandKey(owner))
    durable.push(text !== null && (JSON.parse(text) as { commandRequestId?: string }).commandRequestId === cid)
    if (!state.delivery) return networkError()
    arrived.push(cid)
    state.beforeAnswer?.(cid)
    // Old servers ignore the identity and may execute each re-send; they keep no registry.
    if (typeof state.response === 'number' && state.response >= 400 && state.response < 500 && state.response !== 408) {
      return refused(state.response, state.startCode)
    }
    const existing = registry.get(cid)
    if (existing === 'void') return refused(409, 'command_request_voided')
    const row = state.legacy
      ? { run_id: 'run_1', command_seq: ++events * 10, mode: body.mode, cause: 'user_command' } as Exclude<Entry, 'void'>
      : accept(cid, body.mode) as Exclude<Entry, 'void'>
    if (state.response === 'timeout') return networkError()
    if (typeof state.response === 'number') return refused(state.response)
    if (state.response === 'unreadable') return apiFake.ok({}, 201, { 'x-request-id': 'response_id' })
    return apiFake.ok({
      run: rawRun(row.command_seq + 1),
      ...(!state.legacy ? { command: { command_request_id: cid, ...row, replayed: !!existing } } : {}),
    }, 201)
  })
  for (const action of ['pause', 'resume', 'stop']) {
    apiFake.on(`POST /api/v1/runs/:runId/${action}`, () => {
      if (typeof state.response === 'number') return refused(state.response)
      if (state.response === 'timeout') return networkError()
      return apiFake.ok({ run: rawRun() })
    })
  }

  return {
    clock, state, registry, sent, arrived, generated, durable, tabs, store, accept,
    get events() { return events },
    closeTabs: () => { tabs.splice(0).forEach((close) => close()) },
  }
}
export type Model = ReturnType<typeof createModel>

export type Baseline = 'run' | 'none' | 'unread'

/** One open Flow tab: the real controller, the result watch, and the calls the harness made into them. */
export function createTab(m: Model, options: { username?: string; baseline?: Baseline; store?: ReturnType<Model['store']> } = {}) {
  const { username = 'kim', baseline = 'run' } = options
  const states = reactive<Record<string, FlowRunState>>({ f: { ...createFlowRunState(), readState: baseline === 'unread' ? 'unread' : 'read', run: baseline === 'run' ? { runId: 'run_1', status: 'idle', lastEventSeq: 0, openNodeKeys: [] } : null } })
  const store = options.store ?? m.store()
  const reports: RunStartReport[] = []
  const prepare = vi.fn((): boolean | Promise<boolean> => true), diagnose = vi.fn(), beforePrepare = vi.fn(async () => true)
  const source = createServerFlowGraphSource({ loadFlowCanvas: vi.fn(), saveFlowCanvasLayout: vi.fn(),
    loadFlowRun: fetchCurrentFlowRun, startFlowRun, pauseFlowRun, stopFlowRun, resumeFlowRun,
    lookupFlowRunCommand, voidFlowRunCommand, reportFlowRunStart: (report) => { reports.push(report) } })
  const load = vi.fn(async (runId: string, commandSeq?: number) => toFlowCommandResult({
    run_id: runId, flow_id: 'f', command_seq: commandSeq ?? m.events * 10, latest: true, scope: 'step', started_at: 't', ended_at: 't',
    ended: true, end_seq: (commandSeq ?? 0) + 1, state: 'completed', idle_reason: 'completed', next_state: 'completed',
    counts: { done: 1, failed: 0, waiting: 0 }, nodes: [], failure: null, failures: [], roles: { instruction: [], execution: [], review: [] }, message_count: 0, messages: [],
  }))
  const results = createRunResultWatch({ load })
  // The commands the tab confirmed and handed to the watch, and the heuristic arms it made after a command without one.
  const armed: unknown[] = [], arms: unknown[] = []
  const stopWatch = watch(() => states.f?.confirmedCommand, (command) => {
    if (command) { armed.push(command); results.armCommand('f', command) }
  }, { flush: 'sync' })
  const ctl = createFlowRunControl({ source, projectId: () => 'p', isOpen: () => true, username: () => username,
    commandStore: store, prepare, beforePrepare, diagnose, refresh: () => {} }, states)

  /** Moves the fake clock while the work is in flight (a click tries again by itself), to just past the click's limit. */
  async function drive<T>(work: Promise<T>): Promise<T> {
    let done = false
    void work.then(() => { done = true }, () => { done = true })
    await settle()
    const end = m.clock.now() + RUN_ANSWER_LIMIT_MS + 120_000
    for (let step = 0; !done && m.clock.now() < end; step += 1) {
      await m.clock.advance(step < 60 ? 1_000 : 5_000)
      await settle()
    }
    return work
  }

  /** One run click, driven until it ends. */
  async function click(mode: 'next' | 'all' = 'next'): Promise<boolean> {
    await restoreConnection(m.clock)
    const prior = states.f.run
    const outcome = await drive(ctl.run('f', mode))
    if (outcome && !states.f.run?.command) { arms.push(prior); results.arm('f', prior); results.observe('f', states.f.run) }
    await settle(2)
    return outcome
  }

  /** A double click: the connection comes back once, then both clicks reach the controller in the same tick. */
  async function clickTwice(mode: 'next' | 'all' = 'next'): Promise<boolean[]> {
    await restoreConnection(m.clock)
    const outcomes = await drive(Promise.all([ctl.run('f', mode), ctl.run('f', mode)]))
    await settle(2)
    return outcomes
  }

  /** A fresh read of the Flow (the opening of a tab): it only looks a pending identity up. */
  async function read(elapse = 0): Promise<void> {
    await restoreConnection(m.clock)
    ctl.read('f')
    await settle()
    await m.clock.advance(elapse)
    await settle(2)
  }

  const close = () => { stopWatch(); ctl.clear(); results.dispose() }
  m.tabs.push(close)
  return { states, store, ctl, click, clickTwice, read, prepare, beforePrepare, diagnose, results, load, armed, arms, reports, close }
}

/** The pending record of this tab's owner, as a tab left it before the server answered. */
export function seedRecord(m: Model, state: RunCommandRecord['state'] = 'unconfirmed'): RunCommandRecord {
  const record: RunCommandRecord = { ...owner, v: 1, commandRequestId: X, createdAt: Date.now(), attempts: 1, mode: 'step', state }
  m.store().put(record)
  return record
}
