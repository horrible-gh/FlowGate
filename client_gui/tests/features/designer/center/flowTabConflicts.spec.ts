import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, reactive, type EffectScope } from 'vue'
import type { FlowAiActivity, ProjectGitStatus } from '@/features/project'
import type { ProjectEventSubscription } from '@/features/project/projectEvents'
import { TAB_CONFLICT_EVENTS, TAB_CONFLICT_POLL_MS, useFlowTabConflicts } from '@/features/designer/center/flowTabConflicts'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

type Row = { groupId: string; status?: string; mergeId?: number | null; reviewState?: string | null }

function gitStatus(rows: Row[], enabled = true): ProjectGitStatus {
  return {
    enabled, baseBranch: 'main', slots: [],
    pending: rows.map((row) => ({ groupId: row.groupId, status: row.status ?? 'conflict', mergeId: row.mergeId === undefined ? 7 : row.mergeId,
      acDocId: null, reviewState: row.reviewState ?? null, finalApprovalBound: false, plan: null })),
    baseDirty: { files: [], mergeInProgress: false, aiRun: false },
    baseUntracked: { files: [], truncated: false, total: null },
  }
}

const IDLE: FlowAiActivity = { active: false, runId: null, status: null, actionScope: null, conflictProgress: null }
const resolvingRun = (done: number | null, total: number | null): FlowAiActivity => ({
  active: true, runId: 'r1', status: 'running', actionScope: 'resolve_conflict', conflictProgress: done === null || total === null ? null : { done, total } })

function harness(init: { flows?: string[]; rows?: Row[]; ai?: Record<string, FlowAiActivity>; graph?: Record<string, boolean> } = {}) {
  const world = reactive({
    projectId: 'p' as string | null,
    flows: init.flows ?? ['a', 'b', 'c'],
    graph: (init.graph ?? {}) as Record<string, boolean | undefined>,
  })
  const server = { status: gitStatus(init.rows ?? []) as ProjectGitStatus | null, ai: { ...(init.ai ?? {}) } as Record<string, FlowAiActivity>, statusFails: false, aiFails: false }
  let subscription: ProjectEventSubscription | null = null
  const stop = vi.fn()
  const source = {
    loadStatus: vi.fn(async (_pid: string) => { if (server.statusFails) throw new Error('down'); return server.status }),
    loadAiActivity: vi.fn(async (gid: string) => { if (server.aiFails) throw new Error('down'); return server.ai[gid] ?? IDLE }),
    subscribe: vi.fn((_pid: string, sub: ProjectEventSubscription) => { subscription = sub; return stop }),
  }
  const published = vi.fn()
  const scope: EffectScope = effectScope()
  const marks = scope.run(() => useFlowTabConflicts({
    projectId: () => world.projectId, flows: () => world.flows, graphConflicts: () => world.graph, published, source }))!
  const emit = (type: string, groupId: string) => subscription!.event({ type, groupId, docId: null, payload: { group_id: groupId } })
  return { world, server, source, published, marks, scope, stop, emit, resync: () => subscription!.resync?.() }
}

/** Lets the reads in flight, and the reads they start, settle. */
const flush = () => settle(8)

let current: ReturnType<typeof harness> | null = null
function start(init?: Parameters<typeof harness>[0]) { current = harness(init); return current }

let clock: FakeClock
beforeEach(() => { clock = fakeClock() })
afterEach(() => { current?.scope.stop(); current = null })

describe('useFlowTabConflicts', () => {
  it('reads git/status once for the whole Project and the AI run only for tabs with a conflict', async () => {
    const h = start({ rows: [{ groupId: 'b' }, { groupId: 'zz' }, { groupId: 'c', status: 'waiting' }] })
    await flush()
    expect(h.source.loadStatus).toHaveBeenCalledTimes(1)
    expect(h.source.loadStatus).toHaveBeenCalledWith('p')
    expect(h.source.loadAiActivity.mock.calls.map((call) => call[0])).toEqual(['b'])
    expect(h.marks.value).toEqual({ b: { state: 'conflict' } })
    expect(h.source.subscribe).toHaveBeenCalledWith('p', expect.objectContaining({ events: TAB_CONFLICT_EVENTS }))
    // Nothing is polled while no tab is being resolved.
    await clock.advance(TAB_CONFLICT_POLL_MS * 4)
    expect(h.source.loadStatus).toHaveBeenCalledTimes(1)
    expect(h.source.loadAiActivity).toHaveBeenCalledTimes(1)
  })

  it('shows resolving progress for a tab while its resolver runs, and conflict again when it stops', async () => {
    const h = start({ rows: [{ groupId: 'b' }] })
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'conflict' })
    h.server.ai.b = resolvingRun(1, 46)
    h.emit('ai_invoke_started', 'b')
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: 1, total: 46 })
    // Only the resolving tab is polled: one AI read per interval, no git/status read.
    const statusReads = h.source.loadStatus.mock.calls.length
    h.server.ai.b = resolvingRun(12, 46)
    h.source.loadAiActivity.mockClear()
    await clock.advance(TAB_CONFLICT_POLL_MS)
    await flush()
    expect(h.source.loadAiActivity.mock.calls.map((call) => call[0])).toEqual(['b'])
    expect(h.source.loadStatus).toHaveBeenCalledTimes(statusReads)
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: 12, total: 46 })
    // Stopped with conflicts left: the row stays a conflict.
    delete h.server.ai.b
    h.emit('ai_invoke_finished', 'b')
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'conflict' })
    expect(h.source.loadStatus.mock.calls.length).toBe(statusReads + 1)
    h.source.loadAiActivity.mockClear()
    await clock.advance(TAB_CONFLICT_POLL_MS * 3)
    expect(h.source.loadAiActivity).not.toHaveBeenCalled()
  })

  it('drops the mark when the resolver finishes into a review state, even while the Graph still says conflict', async () => {
    const h = start({ rows: [{ groupId: 'b' }], ai: { b: resolvingRun(45, 46) }, graph: { b: true } })
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: 45, total: 46 })
    delete h.server.ai.b
    h.server.status = gitStatus([{ groupId: 'b', reviewState: 'resolved_pending_review' }])
    h.emit('ai_invoke_finished', 'b')
    await flush()
    expect(h.marks.value).toEqual({})
    // A resolver running again on a review row wins, like the panel's card (gitSession groupCard).
    h.server.ai.b = resolvingRun(0, 3)
    h.emit('ai_invoke_started', 'b')
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: 0, total: 3 })
  })

  it('judges like the Git panel: no resolving mark without a merge id, other AI runs are not resolving, unknown review states stay a conflict', async () => {
    const h = start({
      rows: [{ groupId: 'a', mergeId: null }, { groupId: 'b' }, { groupId: 'c', reviewState: 'open' }],
      ai: { a: resolvingRun(1, 2), b: { active: true, runId: 'r2', status: 'running', actionScope: 'chat' } },
    })
    await flush()
    expect(h.marks.value).toEqual({ a: { state: 'conflict' }, b: { state: 'conflict' }, c: { state: 'conflict' } })
    expect(h.source.loadAiActivity.mock.calls.map((call) => call[0]).sort()).toEqual(['b', 'c'])
  })

  it('shows resolving without numbers when the server gave no count', async () => {
    const h = start({ rows: [{ groupId: 'b' }], ai: { b: resolvingRun(null, null) } })
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: null, total: null })
  })

  it('shows a conflict Git reports although the Graph has none', async () => {
    const h = start({ rows: [{ groupId: 'c' }], graph: { a: false } })
    await flush()
    expect(h.marks.value).toEqual({ c: { state: 'conflict' } })
  })

  it('lets the Graph decide where Git has no conflict row, and asks Git again when the Graph changes', async () => {
    const h = start({ rows: [], graph: { a: false } })
    await flush()
    expect(h.marks.value).toEqual({})
    const reads = h.source.loadStatus.mock.calls.length
    h.world.graph = { a: true }
    await nextTick()
    // Shown at once from the Graph …
    expect(h.marks.value).toEqual({ a: { state: 'conflict' } })
    await flush()
    // … and Git is asked what it is.
    expect(h.source.loadStatus.mock.calls.length).toBe(reads + 1)
    expect(h.marks.value).toEqual({ a: { state: 'conflict' } })
    // Git off: its rows are not used, the Graph still decides.
    h.server.status = gitStatus([{ groupId: 'b' }], false)
    h.emit('git_status_changed', 'b')
    await flush()
    expect(h.marks.value).toEqual({ a: { state: 'conflict' } })
  })

  it('reads on the Git ledger events of open tabs only, and never for an AI run of a tab without a conflict', async () => {
    const h = start({ rows: [] })
    await flush()
    h.source.loadStatus.mockClear()
    h.emit('git_merge_conflict', 'not-open')
    h.emit('ai_invoke_started', 'a')
    h.emit('ai_invoke_finished', 'a')
    await flush()
    expect(h.source.loadStatus).not.toHaveBeenCalled()
    expect(h.source.loadAiActivity).not.toHaveBeenCalled()
    h.server.status = gitStatus([{ groupId: 'c' }])
    h.emit('git_merge_conflict', 'c')
    await flush()
    expect(h.source.loadStatus).toHaveBeenCalledTimes(1)
    expect(h.marks.value).toEqual({ c: { state: 'conflict' } })
    // The conflict is gone (merged / aborted).
    h.server.status = gitStatus([])
    h.emit('git_finalize_done', 'c')
    await flush()
    expect(h.marks.value).toEqual({})
  })

  it('tells of a merge or push of an open tab only', async () => {
    const h = start()
    await flush()
    h.emit('git_pending_changed', 'a')
    h.emit('git_finalize_done', 'zz')
    expect(h.published).not.toHaveBeenCalled()
    h.emit('git_finalize_done', 'a')
    h.emit('gate_publish_job_changed', 'b')
    expect(h.published.mock.calls).toEqual([['a'], ['b']])
  })

  it('coalesces a burst of events into at most one more read', async () => {
    const h = start({ rows: [{ groupId: 'b' }] })
    await flush()
    h.source.loadStatus.mockClear()
    for (let i = 0; i < 5; i += 1) h.emit('git_pending_changed', 'b')
    await flush()
    expect(h.source.loadStatus.mock.calls.length).toBeLessThanOrEqual(2)
  })

  it('keeps the last answer when a read fails, and reads again on resync', async () => {
    const h = start({ rows: [{ groupId: 'b' }], ai: { b: resolvingRun(1, 46) } })
    await flush()
    h.server.statusFails = true
    h.server.aiFails = true
    h.emit('git_status_changed', 'b')
    await clock.advance(TAB_CONFLICT_POLL_MS)
    await flush()
    expect(h.marks.value.b).toEqual({ state: 'resolving', done: 1, total: 46 })
    h.server.statusFails = false
    h.server.aiFails = false
    h.server.status = gitStatus([])
    h.resync()
    await flush()
    expect(h.marks.value).toEqual({})
  })

  it('reads for a newly opened tab, forgets a closed one, and starts over on another Project', async () => {
    const h = start({ flows: ['a'], rows: [{ groupId: 'b' }], ai: { b: resolvingRun(2, 4) } })
    await flush()
    expect(h.marks.value).toEqual({})
    h.source.loadStatus.mockClear()
    h.world.flows = ['a', 'b']
    await flush()
    expect(h.source.loadStatus).toHaveBeenCalledTimes(1)
    expect(h.marks.value).toEqual({ b: { state: 'resolving', done: 2, total: 4 } })
    h.source.loadStatus.mockClear()
    h.source.loadAiActivity.mockClear()
    h.world.flows = ['a']
    await flush()
    expect(h.marks.value).toEqual({})
    await clock.advance(TAB_CONFLICT_POLL_MS * 2)
    expect(h.source.loadStatus).not.toHaveBeenCalled()
    expect(h.source.loadAiActivity).not.toHaveBeenCalled()
    h.world.projectId = 'q'
    await flush()
    expect(h.stop).toHaveBeenCalledTimes(1)
    expect(h.source.subscribe).toHaveBeenLastCalledWith('q', expect.anything())
    expect(h.source.loadStatus).toHaveBeenLastCalledWith('q')
  })

  it('stops reading when disposed', async () => {
    const h = start({ rows: [{ groupId: 'b' }], ai: { b: resolvingRun(1, 46) } })
    await flush()
    h.scope.stop()
    h.source.loadAiActivity.mockClear()
    h.source.loadStatus.mockClear()
    await clock.advance(TAB_CONFLICT_POLL_MS * 3)
    expect(h.source.loadAiActivity).not.toHaveBeenCalled()
    expect(h.source.loadStatus).not.toHaveBeenCalled()
    expect(h.stop).toHaveBeenCalledTimes(1)
  })

  it('without a source (no Project store) only the Graph decides', async () => {
    const world = reactive({ graph: { a: true } as Record<string, boolean | undefined> })
    const scope = effectScope()
    const marks = scope.run(() => useFlowTabConflicts({ projectId: () => 'p', flows: () => ['a', 'b'], graphConflicts: () => world.graph, source: null }))!
    expect(marks.value).toEqual({ a: { state: 'conflict' } })
    world.graph = {}
    await nextTick()
    expect(marks.value).toEqual({})
    scope.stop()
  })
})
