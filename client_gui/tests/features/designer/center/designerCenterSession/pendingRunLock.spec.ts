import { describe, expect, it, onTestFinished } from 'vitest'
import { isReadonly } from 'vue'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { graphReadFake } from '@testkit/seed/features/designer/center/graphReadFake'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'

// The run lock before the run status is confirmed: with neither read telling the status, nothing is edited or run until
// the run read answers; a Graph that fails to load again keeps the known run lock. The Canvas read's run block reaches the
// Graph as the server sent it.

const P = 'p'
const F = 'p.ui.0001'

interface PendingSource extends FlowGraphSource {
  calls: string[]
  canvasRun: { runId: string; status: string } | null | undefined
  failGraph: boolean
  answerRun: ((run: FlowRunInfo | null) => void) | null
  failRun: ((error: Error) => void) | null
}

function pendingSource(canvasRun: PendingSource['canvasRun']): PendingSource {
  const source: PendingSource = {
    isSample: false,
    calls: [],
    canvasRun,
    failGraph: false,
    answerRun: null,
    failRun: null,
    loadGraph: async () => {
      source.calls.push('canvas')
      if (source.failGraph) throw new Error('canvas failed')
      return {
        flowId: F,
        ownership: 'graph',
        viewMode: 'draft',
        draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 1 },
        nodes: [{ id: 'gn_a', kind: 'task', title: 'a', x: 0, y: 0, movable: true, structureEditable: true }],
        edges: [],
        ...(source.canvasRun !== undefined ? { run: source.canvasRun } : {}),
      } as FlowGraph
    },
    // The run read answers only when the test says so.
    loadRun: () => {
      source.calls.push('current')
      return new Promise<FlowRunInfo | null>((resolve, reject) => {
        source.answerRun = resolve
        source.failRun = reject
      })
    },
    startRun: async (_p, flowId, mode) => {
      source.calls.push(`command ${flowId} ${mode}`)
      return { runId: 'run_1', status: 'running', openNodeKeys: [] }
    },
    stopRun: async (_p, runId) => {
      source.calls.push(`stop ${runId}`)
      return { runId, status: 'stopping', openNodeKeys: [] }
    },
    resumeRun: async (_p, runId) => {
      source.calls.push(`resume ${runId}`)
      return { runId, status: 'running', openNodeKeys: [] }
    },
    pauseRun: async (_p, runId) => {
      source.calls.push(`pause ${runId}`)
      return { runId, status: 'paused', openNodeKeys: [] }
    },
  }
  return source
}

async function openPending(source: PendingSource): Promise<DesignerCenterSession> {
  const center = createDesignerCenterSession({ source })
  onTestFinished(() => center.dispose())
  center.setProject(P)
  center.openFlow({ projectId: P, flowId: F, flowName: 'F' })
  await settle(4)
  return center
}

describe('Center session the run lock before the run status is confirmed', () => {
  it('with neither read telling the status, nothing is edited or run until the run read answers', async () => {
    const source = pendingSource(undefined)
    const session = await openPending(source)
    expect(session.activeRunStatus.value.known).toBe(false)
    expect(session.activeRunMarks.value.lock).toBe('unknown')
    expect(session.activeCanValidate.value).toBe(false)
    expect(session.removeNode(F, 'gn_a')).toBe(false)
    expect(await session.runFlow(F, 'next')).toBe(false)
    expect(await session.stopRun(F)).toBe(false)
    expect(source.calls.filter((call) => call !== 'canvas' && call !== 'current')).toEqual([])
    source.answerRun!(null)
    await settle(2)
    expect(session.activeRunStatus.value).toMatchObject({ known: true, run: null })
    expect(session.activeRunMarks.value.lock).toBeNull()
  })

  it('a running Flow is locked by its Canvas read while its run read is pending', async () => {
    const source = pendingSource({ runId: 'run_1', status: 'running' })
    const session = await openPending(source)
    expect(session.activeRunStatus.value).toMatchObject({ known: true, run: { runId: 'run_1', status: 'running' } })
    expect(session.activeRunMarks.value.lock).toBe('run')
    expect(await session.runFlow(F, 'all')).toBe(false)
    expect(source.calls.some((call) => call.startsWith('command'))).toBe(false)
  })

  it('a failed run read is not idle', async () => {
    const source = pendingSource(undefined)
    const session = await openPending(source)
    source.failRun!(new Error('offline'))
    await settle(2)
    expect(session.state.runs[F].readState).toBe('failed')
    expect(session.activeRunMarks.value.lock).toBe('unknown')
    expect(await session.runFlow(F, 'next')).toBe(false)
  })

  it('a Graph that fails to load again keeps the known run lock', async () => {
    const source = pendingSource(undefined)
    const session = await openPending(source)
    source.answerRun!({ runId: 'run_1', status: 'paused', openNodeKeys: [] })
    await settle(2)
    expect(session.activeRunMarks.value.lock).toBe('run')
    source.failGraph = true
    session.retryGraph(F)
    expect(session.activeRunMarks.value.lock).toBe('run')
    await settle(4)
    expect(session.activeGraphLoad.value?.status).toBe('error')
    expect(session.activeRunMarks.value.lock).toBe('run')
  })
})

describe('Canvas read the run block reaches the Graph', () => {
  it(`keeps the run block's status; null is no run; absent says nothing`, () => {
    const running = toFlowCanvas({ flow_id: F, run: { run_id: 'run_1', status: 'running', revision_no: 2, open_node_keys: [] } })
    expect(running.run).toEqual({ runId: 'run_1', status: 'running', revisionNo: 2 })
    expect(toFlowGraph(running).run).toEqual({ runId: 'run_1', status: 'running', revisionNo: 2 })
    expect(toFlowGraph(toFlowCanvas({ flow_id: F, run: null })).run).toBeNull()
    expect('run' in toFlowGraph(toFlowCanvas({ flow_id: F }))).toBe(false)
  })
})
