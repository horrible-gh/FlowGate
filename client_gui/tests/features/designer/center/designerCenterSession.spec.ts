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

function graph(flowId: string, nodeIds: string[] = ['n1', 'n2']): FlowGraph {
  return {
    flowId,
    nodes: nodeIds.map((id, i) => ({ id: `${flowId}:${id}`, kind: 'task', title: id, x: i * 100, y: i * 50 })),
    edges: [],
  }
}

const open = (projectId: string, flowId: string, flowName = flowId.toUpperCase()) => ({ projectId, flowId, flowName })

function setup() {
  const fake = graphReadFake()
  const center = createDesignerCenterSession({ source: fake.source })
  center.setProject('p')
  return { ...fake, center }
}

describe('opening Flows', () => {
  it('opens a Flow of any Project as its own tab, read with the tab’s Project', () => {
    const fake = graphReadFake()
    const center = createDesignerCenterSession({ source: fake.source })
    center.setProject('p')
    center.openFlow(open('p', 'a'))
    center.openFlow(open('q', 'b'))
    expect(center.state.tabs.map((t) => [t.projectId, t.flowId])).toEqual([['p', 'a'], ['q', 'b']])
    expect(fake.source.loadGraph).toHaveBeenNthCalledWith(1, 'p', 'a')
    expect(fake.source.loadGraph).toHaveBeenNthCalledWith(2, 'q', 'b')
    expect(center.activeProjectId.value).toBe('q')
    center.activateFlow('a')
    expect(center.activeProjectId.value).toBe('p')
  })

  it('reads the Graph once for a new tab only; re-activation and tab switches never read again', () => {
    const { center, source } = setup()
    center.openFlow(open('p', 'a'))
    center.openFlow(open('p', 'b'))
    expect(source.loadGraph).toHaveBeenCalledTimes(2)
    expect(source.loadGraph).toHaveBeenNthCalledWith(1, 'p', 'a')
    expect(source.loadGraph).toHaveBeenNthCalledWith(2, 'p', 'b')

    center.openFlow(open('p', 'a'))
    center.activateFlow('b')
    center.activateFlow('a')
    expect(source.loadGraph).toHaveBeenCalledTimes(2)
    expect(center.state.tabs.map((t) => t.flowId)).toEqual(['a', 'b'])
    expect(center.state.activeFlowId).toBe('a')
  })

  it('goes loading -> ready, and error -> retry -> ready', async () => {
    const { center, reads, source } = setup()
    center.openFlow(open('p', 'a'))
    expect(center.activeGraphLoad.value).toEqual({ status: 'loading' })

    reads[0].reject(new Error('서버 오류'))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'error', message: '서버 오류' })

    center.retryGraph('a')
    expect(source.loadGraph).toHaveBeenCalledTimes(2)
    expect(center.activeGraphLoad.value).toEqual({ status: 'loading' })
    reads[1].resolve(graph('a'))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'ready', graph: graph('a') })
  })

  it('a source that throws synchronously ends in the error state', async () => {
    const center = createDesignerCenterSession({
      source: {
        isSample: false,
        loadGraph: () => {
          throw new Error('boom')
        },
      },
    })
    center.setProject('p')
    center.openFlow(open('p', 'a'))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'error', message: 'boom' })
  })

  it('exposes whether the source is sample data', () => {
    expect(createDesignerCenterSession({ source: graphReadFake(true).source }).isSampleSource).toBe(true)
    expect(createDesignerCenterSession({ source: graphReadFake(false).source }).isSampleSource).toBe(false)
    // The default source is the fixture.
    expect(createDesignerCenterSession().isSampleSource).toBe(true)
  })
})

describe('late Graph results are dropped', () => {
  it('after the tab was closed (and a re-opened tab starts fresh)', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    center.closeFlow('a')
    reads[0].resolve(graph('a'))
    await settle()
    expect(center.state.graphs).toEqual({})

    center.openFlow(open('p', 'a'))
    expect(center.activeGraphLoad.value).toEqual({ status: 'loading' })
    reads[0].resolve(graph('a', ['stale']))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'loading' })
    reads[1].resolve(graph('a'))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'ready', graph: graph('a') })
  })

  it('after the Project’s tabs were closed', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    center.closeProjectTabs('p')
    center.openFlow(open('q', 'a'))
    reads[0].resolve(graph('a', ['from-p']))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'loading' })
    reads[1].resolve(graph('a', ['from-q']))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'ready', graph: graph('a', ['from-q']) })
  })

  it('when a newer read of the same Flow started', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    reads[0].reject(new Error('first'))
    await settle()
    center.retryGraph('a')
    center.retryGraph('a')
    reads[2].resolve(graph('a', ['newest']))
    await settle()
    reads[1].resolve(graph('a', ['older']))
    await settle()
    expect(center.activeGraphLoad.value).toEqual({ status: 'ready', graph: graph('a', ['newest']) })
  })
})

describe('Project change', () => {
  it('keeps tabs, active Flow, Graphs, Viewports and Selections; the Project only applies with no tab', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    center.openFlow(open('p', 'b'))
    reads[0].resolve(graph('a'))
    await settle()
    center.activateFlow('a')
    center.selectNode('a', 'a:n1')
    center.recordViewport('a', { x: 1, y: 2, zoom: 0.5 })

    center.setProject('q')
    expect(center.state.projectId).toBe('p')
    expect(center.state.tabs.map((t) => t.flowId)).toEqual(['a', 'b'])
    expect(center.state.activeFlowId).toBe('a')
    expect(center.activeGraphLoad.value).toEqual({ status: 'ready', graph: graph('a') })
    expect(center.activeView.value?.selectedNodeIds).toEqual(['a:n1'])

    center.closeFlow('a')
    center.closeFlow('b')
    expect(center.state.projectId).toBe('q')
    center.setProject(null)
    expect(center.state.projectId).toBeNull()
  })

  it('closeProjectTabs closes only that Project’s tabs', () => {
    const { center } = setup()
    center.openFlow(open('p', 'a'))
    center.openFlow(open('q', 'b'))
    center.closeProjectTabs('p')
    expect(center.state.tabs.map((t) => t.flowId)).toEqual(['b'])
    expect(center.activeProjectId.value).toBe('q')
  })
})

describe('per-tab Viewport and Selection', () => {
  it('keeps each tab’s Viewport / Selection across switches and resets them when a tab is re-opened', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    center.openFlow(open('p', 'b'))
    reads.forEach((r) => r.resolve(graph(r.flowId)))
    await settle()

    center.selectNode('b', 'b:n2')
    center.recordViewport('b', { x: 10, y: 20, zoom: 1.5 })
    center.activateFlow('a')
    expect(center.activeView.value).toEqual({ viewport: null, selectedNodeIds: [], selectedNodeId: null })
    center.selectNode('a', 'a:n1')
    center.recordViewport('a', { x: -5, y: 0, zoom: 0.5 })

    center.activateFlow('b')
    expect(center.activeView.value).toEqual({ viewport: { x: 10, y: 20, zoom: 1.5 }, selectedNodeIds: ['b:n2'], selectedNodeId: 'b:n2' })
    center.activateFlow('a')
    expect(center.activeView.value).toEqual({ viewport: { x: -5, y: 0, zoom: 0.5 }, selectedNodeIds: ['a:n1'], selectedNodeId: 'a:n1' })

    center.closeFlow('a')
    center.openFlow(open('p', 'a'))
    expect(center.activeView.value).toEqual({ viewport: null, selectedNodeIds: [], selectedNodeId: null })
  })

  it('selection is single; null clears it; actions on unknown tabs do nothing', () => {
    const { center } = setup()
    center.openFlow(open('p', 'a'))
    center.selectNode('a', 'a:n1')
    center.selectNode('a', 'a:n2')
    expect(center.activeView.value!.selectedNodeId).toBe('a:n2')
    center.selectNode('a', null)
    expect(center.activeView.value!.selectedNodeId).toBeNull()

    center.selectNode('zzz', 'x')
    center.recordViewport('zzz', { x: 0, y: 0, zoom: 1 })
    center.retryGraph('zzz')
    center.closeFlow('zzz')
    expect(Object.keys(center.state.views)).toEqual(['a'])
  })

  it('a retried Graph keeps the Selection only when that Node still exists, and keeps the Viewport', async () => {
    const { center, reads } = setup()
    center.openFlow(open('p', 'a'))
    reads[0].resolve(graph('a', ['n1', 'n2']))
    await settle()
    center.selectNode('a', 'a:n2')
    center.recordViewport('a', { x: 3, y: 4, zoom: 0.75 })

    center.retryGraph('a')
    reads[1].resolve(graph('a', ['n1', 'n2', 'n3']))
    await settle()
    expect(center.activeView.value).toEqual({ viewport: { x: 3, y: 4, zoom: 0.75 }, selectedNodeIds: ['a:n2'], selectedNodeId: 'a:n2' })

    center.retryGraph('a')
    reads[2].resolve(graph('a', ['n1']))
    await settle()
    expect(center.activeView.value).toEqual({ viewport: { x: 3, y: 4, zoom: 0.75 }, selectedNodeIds: [], selectedNodeId: null })
  })
})

describe('active FlowRef', () => {
  it('is the same object while the same tab stays active, even after other tabs close', () => {
    const { center } = setup()
    center.openFlow(open('p', 'a', 'Alpha'))
    center.openFlow(open('p', 'b', 'Beta'))
    center.openFlow(open('p', 'c', 'Gamma'))
    center.activateFlow('b')
    const ref = center.activeFlowRef.value
    expect(ref).toEqual({ groupId: 'b', name: 'Beta' })

    center.closeFlow('c')
    expect(center.activeFlowRef.value).toBe(ref)
    center.closeFlow('a')
    expect(center.activeFlowRef.value).toBe(ref)
    center.openFlow(open('p', 'b', 'Beta'))
    expect(center.activeFlowRef.value).toBe(ref)

    // A rename replaces it.
    center.openFlow(open('p', 'b', 'Beta 2'))
    expect(center.activeFlowRef.value).toEqual({ groupId: 'b', name: 'Beta 2' })
    expect(center.activeFlowRef.value).not.toBe(ref)
  })

  it('follows the close fallback and is null after the last tab closes', () => {
    const { center } = setup()
    center.openFlow(open('p', 'a', 'Alpha'))
    center.openFlow(open('p', 'b', 'Beta'))
    center.closeFlow('b')
    expect(center.activeFlowRef.value).toEqual({ groupId: 'a', name: 'Alpha' })
    center.closeFlow('a')
    expect(center.activeFlowRef.value).toBeNull()
    expect(center.activeTab.value).toBeNull()
  })
})

describe('read-only state', () => {
  it('the exposed state cannot be changed from outside', () => {
    const { center } = setup()
    center.openFlow(open('p', 'a'))
    expect(isReadonly(center.state)).toBe(true)
    const warnings = consoleCapture(['warn'])
    ;(center.state as { activeFlowId: string | null }).activeFlowId = null
    ;(center.state.views.a as { selectedNodeId: string | null }).selectedNodeId = 'x'
    expect(center.state.activeFlowId).toBe('a')
    expect(center.state.views.a.selectedNodeId).toBeNull()
    expect(warnings.messages('warn').length).toBeGreaterThan(0)
  })
})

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
