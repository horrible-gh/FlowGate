// The run band never shows an older run read's facts beside a newer Canvas read's status:
// - The Canvas read's `run` block carries the band's facts of the same read (command, idle reason, AI executions,
//   waiting cards); flowCanvasApi and serverFlowGraphSource keep each one only when the server sends it.
// - The Center session: a Canvas read newer than the run read (event sequence) tells the run as of itself. An idle
//   reason that changed and a run that completed are the Canvas read's, also when a run read answered before it or an
//   older run response comes after it. An older Canvas read never hides a newer run read, and a Canvas read from an
//   older server (no band facts) shows no older read's reason or executions either.
// - The older run read's node runs stay only for nodes the Canvas read sends none of (a draft view).
import { describe, expect, it, onTestFinished } from 'vitest'
import { reactive } from 'vue'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunInfo, FlowRunNodeInfo } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { REQUESTED_REREAD_MS, createFlowRunControl, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { runBandView } from '@/features/designer/top/designerTop'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'

const P = 'p'
const F = 'p.ui.0083'

/** The Canvas read's `run` block as the server sends it (rev1: with the band's facts of the same read). */
const canvasBlock = (status: string, seq: number, band: Record<string, unknown> | null) => ({
  run_id: 'run_1',
  status,
  revision_no: 1,
  open_node_keys: [],
  last_event_seq: seq,
  ...(band ?? {}),
})

const idleBand = (reason: string) => ({
  mode: 'full',
  idle_reason: reason,
  running_execution_count: 0,
  requested_execution_count: 0,
  execution_limit: 4,
  pending_propagation_count: 0,
  pending_node_keys: [],
})

/** The run read as serverFlowGraphSource.toRunInfo gives it. */
const runRead = (status: string, seq: number, fields: Partial<FlowRunInfo> = {}): FlowRunInfo => ({
  runId: 'run_1',
  status,
  openNodeKeys: [],
  mode: 'full',
  idleReason: null,
  runningExecutionCount: 0,
  requestedExecutionCount: 0,
  executionLimit: 4,
  pendingPropagationCount: 0,
  pendingNodeKeys: [],
  revisionNo: 1,
  lastEventSeq: seq,
  ...fields,
})

describe('Canvas read the run block carries the band facts', () => {
  it('keeps each band fact sent, and none an older server does not send', () => {
    const canvas = toFlowCanvas({ flow_id: F, run: canvasBlock('idle', 15, { ...idleBand('completed'), pending_node_keys: ['gn_b', 3] }) })
    expect(canvas.run).toEqual({
      runId: 'run_1', status: 'idle', revisionNo: 1, lastEventSeq: 15, mode: 'full', idleReason: 'completed',
      runningExecutionCount: 0, requestedExecutionCount: 0, executionLimit: 4, pendingPropagationCount: 0, pendingNodeKeys: ['gn_b'],
    })
    expect(toFlowGraph(canvas).run).toMatchObject({ runId: 'run_1', status: 'idle', lastEventSeq: 15, idleReason: 'completed', runningExecutionCount: 0 })
    const older = toFlowGraph(toFlowCanvas({ flow_id: F, run: canvasBlock('idle', 15, null) })).run!
    for (const key of ['mode', 'idleReason', 'runningExecutionCount', 'requestedExecutionCount', 'executionLimit', 'pendingPropagationCount', 'pendingNodeKeys']) {
      expect(key in older).toBe(false)
    }
  })
})

describe('Center session a newer Canvas read tells the band as of itself', () => {
  interface OrderSource extends FlowGraphSource {
    /** The next Canvas read's run block and its card's node run (null: none, a draft view). */
    canvas: { block: ReturnType<typeof canvasBlock>; nodeRun: FlowGraphNodeRun | null }
    /** The run reads sent, answered only when the test says so (in any order). */
    runReads: Array<(run: FlowRunInfo | null) => void>
  }

  function orderSource(block: ReturnType<typeof canvasBlock>): OrderSource {
    const source: OrderSource = {
      isSample: false,
      canvas: { block, nodeRun: null },
      runReads: [],
      loadGraph: async () => {
        const graph = toFlowGraph(toFlowCanvas({ flow_id: F, run: source.canvas.block }))
        return {
          ...graph,
          ownership: 'graph',
          viewMode: 'revision',
          draft: null,
          nodes: [
            { id: 'gn_t', kind: 'task', title: 't', x: 0, y: 0, movable: true, structureEditable: false, nodeRun: source.canvas.nodeRun },
            { id: 'gn_d', kind: 'task', title: 'd', x: 0, y: 0, movable: true, structureEditable: false, nodeRun: null },
          ],
          edges: [],
        } as FlowGraph
      },
      loadRun: () => new Promise<FlowRunInfo | null>((resolve) => source.runReads.push(resolve)),
      startRun: async () => runRead('running', 1),
      stopRun: async (_p, runId) => ({ runId, status: 'stopping', openNodeKeys: [] }),
      resumeRun: async (_p, runId) => ({ runId, status: 'running', openNodeKeys: [] }),
    }
    return source
  }

  let toolbar: { unmount(): void } | null = null

  async function open(source: OrderSource) {
    const session = createDesignerCenterSession({ source })
    onTestFinished(() => session.dispose())
    session.setProject(P)
    session.openFlow({ projectId: P, flowId: F, flowName: 'F' })
    await settle(4)
    return session
  }

  /** The next Canvas read (a run event, a refresh): its run block, then the run read it sends stays unanswered. */
  async function canvasRead(session: DesignerCenterSession, source: OrderSource, block: ReturnType<typeof canvasBlock>, nodeRun: FlowGraphNodeRun | null = null) {
    source.canvas = { block, nodeRun }
    session.refreshFlow(F)
    await settle(4)
  }

  /** The latest run read answers (an earlier one is outdated by it and dropped by the run control). */
  async function answer(source: OrderSource, run: FlowRunInfo | null) {
    source.runReads[source.runReads.length - 1](run)
    await settle(4)
  }

  const band = (session: DesignerCenterSession) => runBandView(session.activeRunStatus.value.run)

  /** Internal run facts still update; the toolbar renders neither status nor detail. */
  async function drawn(session: DesignerCenterSession) {
    toolbar?.unmount()
    const runBand = band(session)
    const mounted = await mountApp(DesignerToolbar, { props: { runPhase: runBand?.phase ?? 'idle', density: 'normal', zoom: 100, runBand } })
    toolbar = mounted.wrapper
    const wrapper = mounted.wrapper
    const text = (test: string) => (wrapper.find(`[data-test="${test}"]`).exists() ? wrapper.get(`[data-test="${test}"]`).text() : null)
    return { status: text('designer-run-band-status'), detail: text('designer-run-band-detail') }
  }

  it('idle to idle: a changed reason is the newer Canvas read’s, also when an older run response answers after it', async () => {
    const source = orderSource(canvasBlock('idle', 10, idleBand('waiting_approval')))
    const session = await open(source)
    await answer(source, runRead('idle', 10, { idleReason: 'waiting_approval' }))
    expect(await drawn(session)).toEqual({ status: null, detail: null })

    // The person's card was approved and the run completed: the Canvas read (seq 15) comes first, its run read waits.
    await canvasRead(session, source, canvasBlock('idle', 15, idleBand('completed')))
    expect(session.state.runs[F].readState).toBe('reading')
    expect(band(session)).toMatchObject({ phase: 'idle', idleReason: 'completed', running: 0 })
    expect(await drawn(session)).toEqual({ status: null, detail: null })

    // That run read answers with a response older than the Canvas read (seq 10): the order is reversed, the band is not.
    await answer(source, runRead('idle', 10, { idleReason: 'waiting_approval' }))
    expect(session.state.runs[F].readState).toBe('read')
    expect(await drawn(session)).toEqual({ status: null, detail: null })

    // A run read as new as the Canvas read takes over (the same facts).
    await canvasRead(session, source, canvasBlock('idle', 15, idleBand('completed')))
    await answer(source, runRead('idle', 15, { idleReason: 'completed' }))
    expect(session.activeRunStatus.value.run).toMatchObject({ idleReason: 'completed', lastEventSeq: 15 })
    expect(await drawn(session)).toEqual({ status: null, detail: null })
  })

  it('running to idle: a completed run shows no AI execution of the run read before it', async () => {
    const source = orderSource(canvasBlock('running', 12, { ...idleBand('completed'), idle_reason: null, running_execution_count: 1 }))
    const session = await open(source)
    await answer(source, runRead('running', 12, { runningExecutionCount: 1 }))
    expect(await drawn(session)).toEqual({ status: null, detail: null })

    await canvasRead(session, source, canvasBlock('idle', 15, idleBand('completed')))
    expect(band(session)).toMatchObject({ phase: 'idle', idleReason: 'completed', running: 0, requested: 0, command: null })
    expect(await drawn(session)).toEqual({ status: null, detail: null })
    await answer(source, runRead('running', 12, { runningExecutionCount: 1 }))      // late and older
    expect(await drawn(session)).toEqual({ status: null, detail: null })
  })

  it('an older Canvas read never hides a newer run read', async () => {
    const source = orderSource(canvasBlock('idle', 15, idleBand('completed')))
    const session = await open(source)
    await answer(source, runRead('idle', 15, { idleReason: 'completed' }))
    await canvasRead(session, source, canvasBlock('idle', 10, idleBand('waiting_approval')))
    expect(await drawn(session)).toEqual({ status: null, detail: null })                    // run read pending: the one read
    await answer(source, runRead('idle', 15, { idleReason: 'completed' }))
    expect(await drawn(session)).toEqual({ status: null, detail: null })
  })

  it('a newer Canvas read of an older server (no band facts) shows no older reason or execution', async () => {
    const source = orderSource(canvasBlock('running', 12, null))
    const session = await open(source)
    await answer(source, runRead('running', 12, {
      runningExecutionCount: 1, pendingPropagationCount: 1, pendingNodeKeys: ['gn_d'],
      qaResponding: true,
      qaResponders: [{ label: 'Task Q', nodeKey: 'gn_t', cardName: 'Task', itemId: null, seq: null,
        docId: null, responderRunId: null, providerId: null, state: 'running' }],
    }))
    expect(band(session)?.qaResponding).toBe(true)
    expect(band(session)?.qaLabels).toEqual(['Task Q'])
    await canvasRead(session, source, canvasBlock('idle', 15, null))
    expect(band(session)).toEqual({ phase: 'idle', command: null, idleReason: null, running: 0, requested: 0, limit: null,
      pendingCount: 0, pendingNodeKeys: [], qaResponding: false, qaLabels: [] })
  })

  it('the older run read’s node runs stay only for the nodes the newer Canvas read sends none of', async () => {
    const source = orderSource(canvasBlock('running', 12, { ...idleBand('completed'), idle_reason: null, running_execution_count: 1 }))
    const session = await open(source)
    const nodeRuns: FlowRunNodeInfo[] = [
      { nodeKey: 'gn_t', status: 'open', runningExecutionCount: 1, requestedExecutionCount: 0 },
      { nodeKey: 'gn_d', status: 'done', runningExecutionCount: 0, requestedExecutionCount: 0 },
    ]
    await answer(source, runRead('running', 12, { runningExecutionCount: 1, nodeRuns }))
    expect([...session.activeRunMarks.value.nodeRuns.keys()]).toEqual(['gn_t', 'gn_d'])
    const done: FlowGraphNodeRun = { status: 'done', openedAt: null, finishedAt: null, resultDocId: 'd', runningExecutionCount: 0, requestedExecutionCount: 0 }
    await canvasRead(session, source, canvasBlock('idle', 15, idleBand('completed')), done)
    const marks = session.activeRunMarks.value
    expect([...marks.nodeRuns.keys()]).toEqual(['gn_d'])                               // gn_t: the Canvas node run (done)
    expect(marks.activeNodeIds.has('gn_t')).toBe(false)
    expect(marks.protectedNodeIds.has('gn_t')).toBe(true)
  })
})

describe('flowRunControl a requested AI execution is read again until it runs', () => {
  function control(answers: FlowRunInfo[]) {
    const calls: string[] = []
    const source = {
      isSample: false,
      loadGraph: async () => { throw new Error('no canvas') },
      loadRun: async () => {
        calls.push('current')
        return answers.length > 1 ? answers.shift()! : answers[0]
      },
      startRun: async () => runRead('running', 1),
      stopRun: async (_p: string, runId: string) => ({ runId, status: 'stopping', openNodeKeys: [] }),
      resumeRun: async (_p: string, runId: string) => ({ runId, status: 'running', openNodeKeys: [] }),
    } as FlowGraphSource
    const runs = reactive<Record<string, FlowRunState>>({})
    const ctl = createFlowRunControl({ source, projectId: () => P, isOpen: () => true, prepare: () => true, refresh: () => {} }, runs)
    return { ctl, runs, calls }
  }

  it('reads again while an execution is requested, then stops', async () => {
    const clock = fakeClock()
    const { ctl, runs, calls } = control([
      runRead('running', 4, { runningExecutionCount: 0, requestedExecutionCount: 1 }),
      runRead('running', 4, { runningExecutionCount: 1, requestedExecutionCount: 0 }),
    ])
    ctl.read(F)
    await settle(2)
    expect(runBandView(runs[F].run)).toMatchObject({ running: 0, requested: 1 })
    expect(calls).toEqual(['current'])
    await clock.advance(REQUESTED_REREAD_MS)
    await settle(2)
    expect(calls).toEqual(['current', 'current'])
    expect(runBandView(runs[F].run)).toMatchObject({ running: 1, requested: 0 })
    await clock.advance(REQUESTED_REREAD_MS * 3)
    await settle(2)
    expect(calls).toHaveLength(2)                                                          // nothing requested: no more
  })

  it('an idle run or no request is not read again, and closing the Flow drops the read', async () => {
    const clock = fakeClock()
    const idle = control([runRead('idle', 9, { idleReason: 'waiting_approval', requestedExecutionCount: 1 })])
    idle.ctl.read(F)
    await settle(2)
    await clock.advance(REQUESTED_REREAD_MS * 2)
    await settle(2)
    expect(idle.calls).toEqual(['current'])
    const closed = control([runRead('running', 4, { requestedExecutionCount: 1 })])
    closed.ctl.read(F)
    await settle(2)
    closed.ctl.forget(F)
    await clock.advance(REQUESTED_REREAD_MS * 2)
    await settle(2)
    expect(closed.calls).toEqual(['current'])
  })
})
