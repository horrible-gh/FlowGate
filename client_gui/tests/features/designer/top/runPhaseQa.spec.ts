// The run commands while an automatic Q&A responder answers the open Flow's idle run: the server's `qa_responding`
// reaches the run the header reads (the run read, the Canvas read's run block and the Center session's choice between
// them), and only an idle run the server says a responder answers holds Next step / Run all. An idle reason or a
// card's question mark alone never holds, and the next run read without it releases at once.
import { describe, expect, it, onTestFinished } from 'vitest'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import {
  ALL_MENU_TARGETS,
  isMenuCommandEnabled,
  runBandTone,
  runBandView,
  runButtonPhase,
  runCommandHold,
  runPhaseOf,
  type DesignerMenuTargets,
} from '@/features/designer/top/designerTop'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'
import { toFlowRun } from '@/features/project/flowRunApi'

const IDLE_WAITS = ['needs_intervention', 'waiting_confirm', 'waiting_approval'] as const
const held = (run: Parameters<typeof runCommandHold>[0]): DesignerMenuTargets => ({ ...ALL_MENU_TARGETS, runHold: runCommandHold(run) })

describe('the server qa_responding reaches the run the header reads', () => {
  const block = (extra: Record<string, unknown> = {}) => ({
    run_id: 'run_1', flow_id: 'f', revision_no: 1, status: 'idle', idle_reason: 'needs_intervention', mode: 'full',
    open_node_keys: ['gn_1'], last_event_seq: 17, ...extra,
  })

  it('the run read keeps it only when sent', () => {
    expect(toFlowRun(block({ qa_responding: true, qa_responding_node_keys: ['gn_1'] }))?.qaResponding).toBe(true)
    expect(toFlowRun(block({ qa_responding: false }))?.qaResponding).toBe(false)
    const older = toFlowRun(block())!
    expect('qaResponding' in older).toBe(false)                              // an older server: not told
    expect(toFlowRun(block({ qa_responding: 'yes' }))?.qaResponding).toBeUndefined()
  })

  it('the Canvas read\'s run block keeps it only when sent, through to the Graph run', () => {
    const canvas = toFlowCanvas({ flow_id: 'f', run: block({ qa_responding: true }) })
    expect(canvas.run?.qaResponding).toBe(true)
    expect(toFlowGraph(canvas).run?.qaResponding).toBe(true)
    const older = toFlowGraph(toFlowCanvas({ flow_id: 'f', run: block() })).run!
    expect('qaResponding' in older).toBe(false)
  })
})

describe('runCommandHold and the run commands', () => {
  it('idle with qaResponding holds next and all; the buttons are the running run\'s pause and stop', () => {
    for (const reason of IDLE_WAITS) {
      const run = { status: 'idle', idleReason: reason, qaResponding: true }
      expect(runCommandHold(run)).toBe(true)
      expect(runPhaseOf(run.status)).toBe('idle')                             // the band's phase stays the server's
      // The server now pauses / stops such an idle run (stop_run hands the question to a person), so the run buttons
      // follow a running run's: pause and stop. Next and all are not offered.
      const phase = runButtonPhase(run)
      expect(phase).toBe('running')
      const targets = held(run)
      for (const command of ['run.next', 'run.all', 'run.resume', 'run.rerun', 'run.validate'] as const) {
        expect(isMenuCommandEnabled(command, phase, targets)).toBe(false)
      }
      expect(isMenuCommandEnabled('run.next', 'idle', targets)).toBe(false)   // held in either phase
      expect(isMenuCommandEnabled('run.all', 'idle', targets)).toBe(false)
      expect(isMenuCommandEnabled('run.pause', phase, targets)).toBe(true)
      expect(isMenuCommandEnabled('run.stop', phase, targets)).toBe(true)
      expect(isMenuCommandEnabled('view.fit', phase, targets)).toBe(true)
      // The band's own facts and colour are unchanged (the server's status and idle reason only).
      const band = runBandView({ status: 'idle', idleReason: reason })!
      expect(band.phase).toBe('idle')
      expect(runBandTone(band)).toBe(reason === 'waiting_confirm' ? 'neutral' : 'warning')
    }
  })

  it('a person\'s wait with a question mark and no responder (false / not told) is never held', () => {
    for (const reason of IDLE_WAITS) {
      for (const qaResponding of [false, undefined]) {
        const run = { status: 'idle', idleReason: reason, qaResponding, nodeRuns: [{ nodeKey: 'gn_1', status: 'open', question: true }] }
        expect(runCommandHold(run)).toBe(false)
        expect(runButtonPhase(run)).toBe('idle')
        expect(isMenuCommandEnabled('run.next', 'idle', held(run))).toBe(true)
        expect(isMenuCommandEnabled('run.all', 'idle', held(run))).toBe(true)
      }
    }
    expect(runCommandHold(null)).toBe(false)
    expect(runCommandHold(undefined)).toBe(false)
  })

  it('a running or stopping run is never held by qaResponding; a paused run is held and its resume waits', () => {
    for (const status of ['running', 'stopping']) {
      expect(runCommandHold({ status, qaResponding: true })).toBe(false)
    }
    // A paused run is held: its resume goes on with the command, which the server refuses while an AI answers
    // (`resume_run` 409 `qa_responding`); its stop stays.
    expect(runCommandHold({ status: 'paused', qaResponding: true })).toBe(true)
    expect(isMenuCommandEnabled('run.resume', 'paused', held({ status: 'paused', qaResponding: true }))).toBe(false)
    expect(isMenuCommandEnabled('run.stop', 'paused', held({ status: 'paused', qaResponding: true }))).toBe(true)
  })

  it('the run read after the responder ended, failed or handed its question to a person releases at once', () => {
    const answering = { status: 'idle', idleReason: 'needs_intervention', qaResponding: true }
    expect(isMenuCommandEnabled('run.all', 'idle', held(answering))).toBe(false)
    for (const after of [
      { status: 'idle', idleReason: 'needs_intervention', qaResponding: false },   // failed / user_decision: a person's
      { status: 'running', idleReason: null, qaResponding: false },                // answered: the card goes on
      { status: 'idle', idleReason: 'completed', qaResponding: false },
    ]) {
      expect(runCommandHold(after)).toBe(false)
      expect(isMenuCommandEnabled(after.status === 'idle' ? 'run.all' : 'run.pause', runPhaseOf(after.status), held(after))).toBe(true)
    }
  })
})

describe('the Center session follows the newer read', () => {
  const F = 'p.ui.0143'
  const canvasBlock = (seq: number, extra: Record<string, unknown> = {}) => ({
    run_id: 'run_1', status: 'idle', revision_no: 1, open_node_keys: [], last_event_seq: seq, mode: 'full',
    idle_reason: 'needs_intervention', running_execution_count: 0, requested_execution_count: 0, execution_limit: 4,
    pending_propagation_count: 0, pending_node_keys: [], ...extra,
  })
  const runRead = (seq: number, fields: Partial<FlowRunInfo> = {}): FlowRunInfo => ({
    runId: 'run_1', status: 'idle', openNodeKeys: [], mode: 'full', idleReason: 'needs_intervention', runningExecutionCount: 0,
    requestedExecutionCount: 0, executionLimit: 4, pendingPropagationCount: 0, pendingNodeKeys: [], revisionNo: 1,
    lastEventSeq: seq, ...fields,
  })

  interface QaSource extends FlowGraphSource {
    block: ReturnType<typeof canvasBlock>
    runReads: Array<(run: FlowRunInfo | null) => void>
  }

  function qaSource(block: ReturnType<typeof canvasBlock>): QaSource {
    const source: QaSource = {
      isSample: false,
      block,
      runReads: [],
      loadGraph: async () => ({
        ...toFlowGraph(toFlowCanvas({ flow_id: F, run: source.block })),
        ownership: 'graph', viewMode: 'revision', draft: null, edges: [],
        nodes: [{ id: 'gn_1', kind: 'task', title: 't', x: 0, y: 0, movable: true, structureEditable: false, nodeRun: null }],
      }) as FlowGraph,
      loadRun: () => new Promise<FlowRunInfo | null>((resolve) => source.runReads.push(resolve)),
      startRun: async () => runRead(1, { status: 'running' }),
      stopRun: async (_p, runId) => ({ runId, status: 'stopping', openNodeKeys: [] }),
      resumeRun: async (_p, runId) => ({ runId, status: 'running', openNodeKeys: [] }),
    }
    return source
  }

  async function open(source: QaSource): Promise<DesignerCenterSession> {
    const session = createDesignerCenterSession({ source })
    onTestFinished(() => session.dispose())
    session.setProject('p')
    session.openFlow({ projectId: 'p', flowId: F, flowName: 'F' })
    await settle(4)
    return session
  }
  const hold = (session: DesignerCenterSession) => runCommandHold(session.activeRunStatus.value.run)

  it('held while the server says so; the next read without it (Canvas first, then the run read) releases', async () => {
    const source = qaSource(canvasBlock(17, { qa_responding: true }))
    const center = await open(source)
    expect(hold(center)).toBe(true)                                          // the Canvas read alone
    source.runReads[source.runReads.length - 1](runRead(17, { qaResponding: true }))
    await settle(4)
    expect(center.activeRunStatus.value.run?.qaResponding).toBe(true)
    expect(hold(center)).toBe(true)

    // The responder failed and the question went to a person: the next Canvas read (newer) says false at once.
    source.block = canvasBlock(18, { qa_responding: false })
    center.refreshFlow(F)
    await settle(4)
    expect(hold(center)).toBe(false)
    source.runReads[source.runReads.length - 1](runRead(18, { qaResponding: false }))
    await settle(4)
    expect(hold(center)).toBe(false)
  })

  it('a newer Canvas read of an older server (no qa_responding) does not keep an older run read\'s hold', async () => {
    const source = qaSource(canvasBlock(17, { qa_responding: true }))
    const center = await open(source)
    source.runReads[source.runReads.length - 1](runRead(17, { qaResponding: true }))
    await settle(4)
    source.block = canvasBlock(19)
    center.refreshFlow(F)
    await settle(4)
    expect(hold(center)).toBe(false)
  })
})
