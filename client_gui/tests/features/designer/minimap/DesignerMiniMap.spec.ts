import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { mountApp } from '@testkit/mount/mountApp'
import { BOX, canvasNodeIds, edgeIds, graphOf, mountColumn, nodeIds, sizeBox, viewRect } from '@testkit/seed/features/designer/minimap/minimapScene'
import { settle } from '@testkit/time/settle'
import DesignerMiniMap from '@/features/designer/minimap/DesignerMiniMap.vue'

type View = { x: number; y: number; zoom: number }

describe('DesignerMiniMap drawing', () => {
  async function mountMap(props: Record<string, unknown>) {
    const { wrapper } = await mountApp(DesignerMiniMap, {
      props: { flowId: 'f', graph: graphOf('f'), viewport: { x: 0, y: 0, zoom: 1 }, canvasSize: { width: 800, height: 600 }, ...props },
    })
    return wrapper
  }

  it('draws the Graph Nodes, the execution Edges the Canvas draws and the shown area', async () => {
    const w = await mountMap({ viewport: { x: -100, y: 50, zoom: 2 } })
    expect(nodeIds(w)).toEqual(['f:n1', 'f:n2'])
    expect(edgeIds(w)).toEqual(['f:e1'])
    expect(viewRect(w)).toEqual([50, -25, 400, 300])
    expect(w.get('[data-test="designer-minimap"]').attributes('data-empty')).toBe('false')
    // No buttons and no text of its own.
    expect(w.findAll('button')).toHaveLength(0)
    expect(w.text()).toBe('')
  })

  it('draws nothing without a Graph or with an empty Graph, and no shown area without a Canvas size', async () => {
    const w = await mountMap({ graph: null })
    expect(w.get('[data-test="designer-minimap"]').attributes('data-empty')).toBe('true')
    expect(w.find('svg').exists()).toBe(false)
    await w.setProps({ graph: { flowId: 'f', nodes: [], edges: [] } })
    expect(w.find('svg').exists()).toBe(false)
    await w.setProps({ graph: graphOf('f'), canvasSize: null })
    expect(nodeIds(w)).toEqual(['f:n1', 'f:n2'])
    expect(w.find('[data-test="designer-minimap-viewport"]').exists()).toBe(false)
  })

  it('moves the Viewport in all directions and keeps its map boundary fixed', async () => {
    const w = await mountMap({ viewport: { x: 0, y: 0, zoom: 2 } })
    sizeBox(w)
    const svg = w.get('[data-test="designer-minimap-svg"]')
    const [bx, by, bw, bh] = svg.attributes('viewBox')!.split(' ').map(Number)
    const scale = Math.min(BOX.width / bw, BOX.height / bh)
    const at = (x: number, y: number) => ({
      clientX: BOX.left + (x - bx) * scale,
      clientY: BOX.top + (y - by) * scale,
    })

    await svg.trigger('pointerdown', { button: 0, pointerId: 1, ...at(200, 150) })
    await svg.trigger('pointermove', { pointerId: 1, ...at(300, 250) })
    const moved = w.emitted('viewport-change')!.at(-1)![0] as View
    expect(moved).toEqual({ x: -200, y: -200, zoom: 2 })
    await w.setProps({ viewport: moved })
    expect(svg.attributes('viewBox')).toBe(`${bx} ${by} ${bw} ${bh}`)
    await svg.trigger('pointerup', { pointerId: 1 })
    expect(w.emitted('viewport-commit')).toEqual([[moved]])

    await svg.trigger('pointerdown', { button: 0, pointerId: 2, ...at(999, 999) })
    const corner = w.emitted('viewport-change')!.at(-1)![0] as View
    expect(corner.x).toBeCloseTo(-(bw - 400) * 2)
    expect(corner.y).toBeCloseTo(-(bh - 300) * 2)
    await w.setProps({ viewport: corner })
    expect(svg.attributes('viewBox')).toBe(`${bx} ${by} ${bw} ${bh}`)
    await svg.trigger('pointercancel', { pointerId: 2 })

    await svg.trigger('pointerdown', { button: 0, pointerId: 3, ...at(0, 0) })
    const origin = w.emitted('viewport-change')!.at(-1)![0] as View
    expect(origin.x).toBeCloseTo(0)
    expect(origin.y).toBeCloseTo(0)
    expect(origin.zoom).toBe(2)
    await svg.trigger('pointerup', { pointerId: 3 })
  })

  it('drops a drag when the Flow changes and ignores presses with nothing shown', async () => {
    const w = await mountMap({})
    sizeBox(w)
    await w.get('[data-test="designer-minimap-svg"]').trigger('pointerdown', { button: 0, pointerId: 1, clientX: 15, clientY: 25 })
    const changes = w.emitted('viewport-change')?.length ?? 0
    await w.setProps({ flowId: 'g', graph: graphOf('g') })
    sizeBox(w)
    await w.get('[data-test="designer-minimap-svg"]').trigger('pointermove', { pointerId: 1, clientX: 100, clientY: 100 })
    await w.get('[data-test="designer-minimap-svg"]').trigger('pointerup', { pointerId: 1 })
    expect(w.emitted('viewport-change')?.length ?? 0).toBe(changes)
    expect(w.emitted('viewport-commit')).toBeUndefined()

    await w.setProps({ canvasSize: null })
    await w.get('[data-test="designer-minimap-svg"]').trigger('pointerdown', { button: 0, pointerId: 3, clientX: 50, clientY: 50 })
    expect(w.emitted('viewport-change')?.length ?? 0).toBe(changes)
  })
})

describe('DesignerMiniMap with the real Canvas and Center session', () => {
  it('draws the active Flow’s Canvas Nodes / Edges and the Canvas size Vue Flow measured', async () => {
    const { wrapper: w, center, open } = await mountColumn()
    expect(w.get('[data-test="designer-minimap"]').attributes('data-empty')).toBe('true')
    await open('a')
    expect(nodeIds(w)).toEqual(canvasNodeIds(w))
    expect(edgeIds(w)).toEqual(['a:e1'])
    expect(center.canvasSize.value).toEqual({ width: 800, height: 600 })
  })

  it('follows Canvas Pan / Zoom, and its own moves pan the Canvas and are stored', async () => {
    const { wrapper: w, center, saves, open } = await mountColumn()
    await open('a')
    await useVueFlow('designer-canvas:a').setViewport({ x: -100, y: 60, zoom: 2 })
    await settle(4)
    // The shown area is the session's Viewport (as the Canvas reported it) over the Canvas size.
    const before = center.activeView.value!.viewport!
    expect(before.zoom).toBe(2)
    expect(viewRect(w)).toEqual([-before.x / 2 || 0, -before.y / 2 || 0, 400, 300])

    sizeBox(w)
    const svg = w.get('[data-test="designer-minimap-svg"]')
    const [bx, by, bw, bh] = svg.attributes('viewBox')!.split(' ').map(Number)
    const scale = Math.min(BOX.width / bw, BOX.height / bh)
    const at = (x: number, y: number) => ({
      clientX: BOX.left + (BOX.width - bw * scale) / 2 + (x - bx) * scale,
      clientY: BOX.top + (BOX.height - bh * scale) / 2 + (y - by) * scale,
    })
    const [vx, vy] = viewRect(w)
    await svg.trigger('pointerdown', { button: 0, pointerId: 1, ...at(vx + 200, vy + 150) })
    await svg.trigger('pointermove', { pointerId: 1, ...at(vx + 250, vy + 200) })
    await svg.trigger('pointerup', { pointerId: 1 })
    await settle(4)
    const view = center.activeView.value!.viewport!
    expect(view.zoom).toBe(2)
    // Dragged 50 World units right and down at zoom 2: the Canvas moved 100px the other way.
    expect(view.x).toBeCloseTo(before.x - 100)
    expect(view.y).toBeCloseTo(before.y - 100)
    expect(w.get('[data-test="designer-canvas"]').attributes('data-zoom')).toBe('2')
    expect(w.get('.vue-flow__transformationpane').attributes('style')).toContain(`translate(${view.x}px,${view.y}px) scale(2)`)
    expect(saves.some((s) => s.flowId === 'a' && s.change.viewport?.zoom === 2)).toBe(true)
  })

  it('shrinks a temporary Canvas exploration and keeps space occupied by a moved Node', async () => {
    const { wrapper: w, center, open } = await mountColumn()
    await open('a')
    center.recordViewport('a', { x: 0, y: 0, zoom: 1 })
    await settle(4)
    const initial = w.get('[data-test="designer-minimap-svg"]').attributes('viewBox')!
    center.recordViewport('a', { x: -2400, y: -1800, zoom: 1 })
    await settle(4)
    const explored = w.get('[data-test="designer-minimap-svg"]').attributes('viewBox')!
    expect(Number(explored.split(' ')[2])).toBeGreaterThan(Number(initial.split(' ')[2]))
    center.recordViewport('a', { x: 0, y: 0, zoom: 1 })
    await settle(4)
    expect(w.get('[data-test="designer-minimap-svg"]').attributes('viewBox')).toBe(initial)

    center.moveNode('a', 'a:n2', 2800, 1900)
    await settle(4)
    const occupied = w.get('[data-test="designer-minimap-svg"]').attributes('viewBox')!
    expect(Number(occupied.split(' ')[2])).toBeGreaterThan(Number(initial.split(' ')[2]))
    expect(w.get('[data-test="designer-minimap-node"][data-node-id="a:n2"]').attributes('x')).toBe('2800')
  })

  it('follows a Node move and a changed Edge set of the shown Graph', async () => {
    const { wrapper: w, center, graphs, open } = await mountColumn()
    await open('a')
    center.moveNode('a', 'a:n2', 520, 260)
    await settle(4)
    const moved = w.get('[data-test="designer-minimap-node"][data-node-id="a:n2"]')
    expect([moved.attributes('x'), moved.attributes('y')]).toEqual(['520', '260'])

    graphs.a = { ...graphOf('a'), edges: [] }
    center.retryGraph('a')
    await settle(4)
    expect(edgeIds(w)).toEqual([])
  })

  it('switches with the Flow tab, keeps nothing of a closed Flow and draws a v0.1 Flow the same way', async () => {
    const { wrapper: w, center, open } = await mountColumn()
    await open('a')
    await open('legacy')
    expect(w.get('[data-test="designer-minimap"]').attributes('data-flow-id')).toBe('legacy')
    expect(nodeIds(w)).toEqual(['legacy:doc1', 'legacy:doc2', 'legacy:doc3'])
    expect(edgeIds(w)).toEqual(['legacy:x1', 'legacy:x2'])
    expect(w.find('[data-test="designer-minimap-viewport"]').exists()).toBe(true)

    center.activateFlow('a')
    await settle(4)
    expect(nodeIds(w)).toEqual(['a:n1', 'a:n2'])
    center.closeFlow('a')
    center.closeFlow('legacy')
    await settle(4)
    expect(w.get('[data-test="designer-minimap"]').attributes('data-empty')).toBe('true')
    expect(w.findAll('[data-test="designer-minimap-node"]')).toHaveLength(0)
  })

  it('moves the v0.1 Flow’s Canvas from the MiniMap too', async () => {
    const { wrapper: w, center, open } = await mountColumn()
    await open('legacy')
    sizeBox(w)
    const before = center.activeView.value!.viewport ?? { x: 0, y: 0, zoom: 1 }
    const svg = w.get('[data-test="designer-minimap-svg"]')
    await svg.trigger('pointerdown', { button: 0, pointerId: 1, clientX: BOX.left + BOX.width - 1, clientY: BOX.top + BOX.height - 1 })
    await svg.trigger('pointerup', { pointerId: 1 })
    await settle(4)
    const after = center.activeView.value!.viewport!
    expect(after.zoom).toBe(before.zoom)
    expect(after.x === before.x && after.y === before.y).toBe(false)
  })

  it('takes a new Canvas size after a resize (Canvas or Bottom Dock)', async () => {
    const { wrapper: w, center, open } = await mountColumn()
    await open('a')
    await useVueFlow('designer-canvas:a').setViewport({ x: 0, y: 0, zoom: 1 })
    await settle(4)
    expect(viewRect(w)).toEqual([0, 0, 800, 600])
    elementSize(HTMLElement.prototype, { width: 640, height: 360 })
    // Vue Flow measures its area again on a resize (its observer or the window event).
    window.dispatchEvent(new Event('resize'))
    await settle(4)
    expect(center.canvasSize.value).toEqual({ width: 640, height: 360 })
    expect(viewRect(w)).toEqual([0, 0, 640, 360])
  })
})
