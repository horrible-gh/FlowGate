import type { VueWrapper } from '@vue/test-utils'
import { serveIdleCanvasCompanions } from '@testkit/seed/features/designer/center/canvasCompanionReads'
import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { beforeEach, describe, expect, it } from 'vitest'
import DesignerCenter from '@/features/designer/center/DesignerCenter.vue'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { graphReadFake, type PendingGraphRead } from '@testkit/seed/features/designer/center/graphReadFake'
import { canvasEnvironment } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// jsdom does not place Edges or replay d3 gestures, so these tests check the tabs, the Canvas nodes and the viewport.

let center: DesignerCenterSession
let reads: PendingGraphRead[] = []

function createCenter(isSample = true) {
  const fake = graphReadFake(isSample)
  reads = fake.reads
  center = createDesignerCenterSession({ source: fake.source })
  center.setProject('p')
}

function graphOf(flowId: string, nodes: Array<[string, string, string?]> = [['n1', 'requirement', 'done'], ['n2', 'task']]): FlowGraph {
  return {
    flowId,
    nodes: nodes.map(([id, kind, state], i) => ({ id: `${flowId}:${id}`, kind, title: `${flowId} ${id}`, state, x: i * 260, y: i * 80 })),
    edges: nodes.length > 1 ? [{ id: `${flowId}:e1`, source: `${flowId}:${nodes[0][0]}`, target: `${flowId}:${nodes[1][0]}` }] : [],
  }
}

async function mountCenter(): Promise<VueWrapper> {
  return (await mountApp(DesignerCenter, { props: { center } })).wrapper
}

async function openReady(flowId: string, name: string, graph: FlowGraph = graphOf(flowId)) {
  center.openFlow({ projectId: 'p', flowId, flowName: name })
  await settle(4)
  reads.filter((r) => r.flowId === flowId).at(-1)!.resolve(graph)
  await settle(4)
}

const get = (w: VueWrapper, test: string) => w.get(`[data-test="${test}"]`)
const tabs = (w: VueWrapper) => w.findAll('[data-test="designer-flow-tab"]')
const tabButton = (w: VueWrapper, flowId: string) => w.get(`[data-test="designer-flow-tab"][data-flow-id="${flowId}"] [role="tab"]`)
const nodeCard = (w: VueWrapper, nodeId: string) => w.get(`[data-test="designer-canvas-node"][data-node-id="${nodeId}"]`)

beforeEach(() => {
  serveIdleCanvasCompanions()
  canvasEnvironment()
  createCenter()
})

describe('DesignerCenter — empty / loading / error', () => {
  // no open Flow leaves the Canvas area empty — no guidance text.
  it('without tabs leaves the Canvas area empty: no guidance text, no state and no Canvas', async () => {
    const w = await mountCenter()
    expect(get(w, 'designer-center').exists()).toBe(true)
    expect(tabs(w)).toHaveLength(0)
    expect(w.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
    const area = w.get('.designer-center-canvas-area')
    expect(area.element.children).toHaveLength(0)
    expect(area.text()).toBe('')
    expect(w.text()).not.toMatch(/열린 플로우 없음|더블클릭/)
    expect(w.find('[data-test="designer-canvas-loading"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-canvas"]').exists()).toBe(false)
  })

  it('shows loading, then the error with its message, and Retry reads again into the Canvas', async () => {
    const w = await mountCenter()
    center.openFlow({ projectId: 'p', flowId: 'a', flowName: 'Alpha' })
    await settle(4)
    expect(get(w, 'designer-canvas-loading').text()).toContain('그래프를 불러오는 중')
    expect(w.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)

    reads[0].reject(new Error('연결이 끊어졌습니다'))
    await settle(4)
    const error = get(w, 'designer-canvas-error')
    expect(error.text()).toContain('그래프를 불러오지 못했습니다')
    expect(error.text()).toContain('연결이 끊어졌습니다')
    expect(w.find('[data-test="designer-canvas"]').exists()).toBe(false)

    await get(w, 'designer-canvas-retry').trigger('click')
    await settle(4)
    expect(reads).toHaveLength(2)
    expect(w.find('[data-test="designer-canvas-loading"]').exists()).toBe(true)
    reads[1].resolve(graphOf('a'))
    await settle(4)
    expect(get(w, 'designer-canvas').attributes('data-flow-id')).toBe('a')
  })
})

describe('DesignerCenter — Flow Tabs', () => {
  it('updates an inactive Flow conflict mark from the same card facts and removes it after resolution', async () => {
    const w = await mountCenter()
    const base = graphOf('a')
    const graph = { ...base, nodes: base.nodes.map(node => ({ ...node, nodeRun: { status: 'done', openedAt: null, finishedAt: null, resultDocId: null, integrationStatus: 'conflict' } })) }
    await openReady('a', 'Alpha', graph)
    await openReady('b', 'Beta')
    expect(tabButton(w, 'a').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(true)
    expect(tabButton(w, 'b').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(false)
    center.refreshFlow('a')
    await settle(4)
    const resolved = graphOf('a')
    reads.filter(r => r.flowId === 'a').at(-1)!.resolve(resolved)
    await settle(4)
    expect(tabButton(w, 'a').find('[data-test="designer-flow-tab-conflict"]').exists()).toBe(false)
  })

  it('shows each tab with aria-selected, activates on click and closes with its own button', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')
    await openReady('b', 'Beta')
    await openReady('c', 'Gamma')

    expect(get(w, 'designer-flow-tabs').attributes('role')).toBe('tablist')
    expect(get(w, 'designer-flow-tabs').attributes('aria-label')).toBe('열린 플로우')
    expect(tabs(w).map((t) => t.attributes('data-flow-id'))).toEqual(['a', 'b', 'c'])
    expect(tabs(w).map((t) => t.get('[role="tab"]').text())).toEqual(['Alpha', 'Beta', 'Gamma'])
    expect(tabButton(w, 'c').attributes('aria-selected')).toBe('true')
    expect(tabButton(w, 'a').attributes('aria-selected')).toBe('false')
    expect(tabButton(w, 'c').attributes('tabindex')).toBe('0')
    expect(tabButton(w, 'a').attributes('tabindex')).toBe('-1')
    // The close button sits next to the tab button, never inside it.
    expect(tabButton(w, 'a').find('button').exists()).toBe(false)

    await tabButton(w, 'a').trigger('click')
    expect(center.state.activeFlowId).toBe('a')
    expect(tabButton(w, 'a').attributes('aria-selected')).toBe('true')

    const close = w.get('[data-test="designer-flow-tab"][data-flow-id="a"] [data-test="designer-flow-tab-close"]')
    expect(close.attributes('aria-label')).toBe('Alpha 닫기')
    await close.trigger('click')
    expect(tabs(w).map((t) => t.attributes('data-flow-id'))).toEqual(['b', 'c'])
    expect(center.state.activeFlowId).toBe('b')
  })

  it('shows the open subflow in the tab and nothing over the Canvas; the Flow name returns to the main Canvas', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')
    center.openCanvas('a', 'gn_s', undefined, 'Payment')
    await settle(4)
    reads.at(-1)!.resolve(graphOf('a'))
    await settle(4)
    expect(tabs(w)[0]!.get('[data-test="designer-flow-tab-subflow"]').text()).toContain('Payment')
    expect([...w.get('.designer-center-canvas-area').element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    await tabButton(w, 'a').trigger('click')
    await settle(4)
    expect(center.activeSubflow.value).toBeNull()
    expect(w.find('[data-test="designer-flow-tab-subflow"]').exists()).toBe(false)
  })

  it('left / right arrows move to the previous / next tab with wrap-around, and focus follows', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')
    await openReady('b', 'Beta')
    await openReady('c', 'Gamma')

    await tabButton(w, 'c').trigger('keydown', { key: 'ArrowRight' })
    await settle()
    expect(center.state.activeFlowId).toBe('a')
    expect(document.activeElement).toBe(tabButton(w, 'a').element)

    await tabButton(w, 'a').trigger('keydown', { key: 'ArrowLeft' })
    await settle()
    expect(center.state.activeFlowId).toBe('c')
    expect(document.activeElement).toBe(tabButton(w, 'c').element)

    await tabButton(w, 'c').trigger('keydown', { key: 'ArrowLeft' })
    expect(center.state.activeFlowId).toBe('b')
  })
})

describe('DesignerCenter — Canvas', () => {
  it('renders one FlowGate Node card per Graph Node with kind, state and title', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha', graphOf('a', [['n1', 'requirement', 'done'], ['n2', 'task'], ['n3', 'mystery', 'weird']]))

    const canvas = get(w, 'designer-canvas')
    expect(canvas.attributes('aria-label')).toBe('Alpha 캔버스')
    const cards = w.findAll('[data-test="designer-canvas-node"]')
    expect(cards.map((c) => c.attributes('data-node-id'))).toEqual(['a:n1', 'a:n2', 'a:n3'])
    expect(cards.map((c) => c.attributes('data-kind'))).toEqual(['requirement', 'task', 'unknown'])
    expect(cards.map((c) => c.get('[data-test="designer-canvas-node-kind"]').text())).toEqual(['요구사항', '작업', '노드'])
    expect(cards.map((c) => c.get('[data-test="designer-canvas-node-title"]').text())).toEqual(['a n1', 'a n2', 'a n3'])
    const state = cards[0].get('[data-test="designer-canvas-node-state"]')
    expect(state.attributes('role')).toBe('img')
    expect(state.attributes('aria-label')).toBe('완료')
    // No state, and an unknown state key, both show no state.
    expect(cards[1].find('[data-test="designer-canvas-node-state"]').exists()).toBe(false)
    expect(cards[2].find('[data-test="designer-canvas-node-state"]').exists()).toBe(false)
    // FlowGate's own look: the library's default theme is not loaded.
    expect(w.find('.vue-flow__node-default').exists()).toBe(false)
  })

  it('a Node click selects that one Node; another click moves it; a pane click clears it', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')

    await nodeCard(w, 'a:n1').trigger('click')
    expect(center.activeView.value!.selectedNodeId).toBe('a:n1')
    expect(nodeCard(w, 'a:n1').classes()).toContain('is-selected')
    expect(get(w, 'designer-canvas').attributes('data-selected-node-id')).toBe('a:n1')

    await nodeCard(w, 'a:n2').trigger('click')
    expect(center.activeView.value!.selectedNodeId).toBe('a:n2')
    expect(nodeCard(w, 'a:n1').classes()).not.toContain('is-selected')
    expect(nodeCard(w, 'a:n2').classes()).toContain('is-selected')

    // Clicking the selected Node again keeps it (no toggle).
    await nodeCard(w, 'a:n2').trigger('click')
    expect(center.activeView.value!.selectedNodeId).toBe('a:n2')

    await w.get('.vue-flow__pane').trigger('click')
    expect(center.activeView.value!.selectedNodeId).toBeNull()
    expect(w.findAll('.is-selected')).toHaveLength(0)
    expect(get(w, 'designer-canvas').attributes('data-selected-node-id')).toBe('')
  })

  it('reports Vue Flow Viewport changes to the session', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')

    await useVueFlow('designer-canvas:a').setViewport({ x: -40, y: -20, zoom: 0.5 })
    await settle(4)
    expect(center.activeView.value!.viewport).toEqual({ x: -40, y: -20, zoom: 0.5 })
    expect(get(w, 'designer-canvas').attributes('data-zoom')).toBe('0.5')
  })

  it('clamps panning past the Canvas origin when all Nodes have nonnegative coordinates', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')

    await useVueFlow('designer-canvas:a').setViewport({ x: 40, y: -20, zoom: 0.5 })
    await settle(4)
    expect(center.activeView.value!.viewport).toEqual({ x: 0, y: -20, zoom: 0.5 })
    expect(w.get('.vue-flow__transformationpane').attributes('style')).toContain('translate(0px,-20px) scale(0.5)')
  })

  it('applies a Viewport set on the session from elsewhere (later Minimap / Toolbar)', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')

    center.recordViewport('a', { x: -12, y: -34, zoom: 1.5 })
    await settle(4)
    expect(get(w, 'designer-canvas').attributes('data-zoom')).toBe('1.5')
    expect(w.get('.vue-flow__transformationpane').attributes('style')).toContain('translate(-12px,-34px) scale(1.5)')
  })

  it('switching tabs swaps the Canvas Flow and Nodes and restores the other tab’s Selection and Viewport', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha')
    await openReady('b', 'Beta', graphOf('b', [['x1', 'test'], ['x2', 'approval'], ['x3', 'memo']]))

    expect(get(w, 'designer-canvas').attributes('data-flow-id')).toBe('b')
    expect(w.findAll('[data-test="designer-canvas-node"]').map((c) => c.attributes('data-node-id'))).toEqual(['b:x1', 'b:x2', 'b:x3'])
    await nodeCard(w, 'b:x3').trigger('click')
    await useVueFlow('designer-canvas:b').setViewport({ x: -5, y: -6, zoom: 0.75 })
    await settle(4)

    await tabButton(w, 'a').trigger('click')
    await settle(4)
    expect(get(w, 'designer-canvas').attributes('data-flow-id')).toBe('a')
    expect(w.findAll('[data-test="designer-canvas-node"]').map((c) => c.attributes('data-node-id'))).toEqual(['a:n1', 'a:n2'])
    expect(w.findAll('.is-selected')).toHaveLength(0)
    await nodeCard(w, 'a:n1').trigger('click')

    await tabButton(w, 'b').trigger('click')
    await settle(4)
    expect(get(w, 'designer-canvas').attributes('data-flow-id')).toBe('b')
    expect(nodeCard(w, 'b:x3').classes()).toContain('is-selected')
    expect(get(w, 'designer-canvas').attributes('data-zoom')).toBe('0.75')
    expect(w.get('.vue-flow__transformationpane').attributes('style')).toContain('translate(-5px,-6px) scale(0.75)')
    expect(center.state.views.a.selectedNodeId).toBe('a:n1')
  })

  it('renders the Canvas for a real data source', async () => {
    createCenter(false)
    const w = await mountCenter()
    await openReady('a', 'Alpha')
    expect(w.find('[data-test="designer-canvas"]').exists()).toBe(true)
  })

  // no empty-Graph text (and no replacement for it).
  it('a Graph without Nodes keeps the Canvas and shows no empty-Graph text', async () => {
    const w = await mountCenter()
    await openReady('a', 'Alpha', { flowId: 'a', nodes: [], edges: [] })
    expect(get(w, 'designer-canvas').attributes('data-zoom')).toBe('1')
    expect(w.find('[data-test="designer-canvas-empty-graph"]').exists()).toBe(false)
    expect(get(w, 'designer-canvas').text()).not.toContain('표시할 노드가 없습니다')
    expect(w.findAll('[data-test="designer-canvas-node"]')).toHaveLength(0)
  })
})
