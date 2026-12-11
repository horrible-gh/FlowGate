import { defineComponent, h } from 'vue'
import { describe, expect, it } from 'vitest'
import FlowEdgePath from '@/features/designer/center/canvas/FlowEdgePath.vue'
import { mountApp } from '@testkit/mount/mountApp'

// The edge is an svg child, so it is mounted inside an svg root.
const EdgeHost = defineComponent({
  render: () => h('svg', [h(FlowEdgePath, { id: 'e1', sourceX: 0, sourceY: 0, targetX: 200, targetY: 100 })]),
})

describe('FlowEdgePath', () => {
  it('draws an orthogonal path and an arrow head that ends at the target anchor', async () => {
    const { wrapper: w } = await mountApp(EdgeHost)
    const edge = w.get('[data-test="designer-canvas-edge"]')
    expect(edge.attributes('data-edge-id')).toBe('e1')
    const path = edge.get('[data-test="designer-canvas-edge-path"]').attributes('d')
    expect(path).toBe('M0,0 L100,0 L100,100 L191,100')
    const arrow = edge.get('[data-test="designer-canvas-edge-arrow"]').attributes('d')
    // Tip on the target anchor; the base sits left of it (target handle on the left side).
    expect(arrow).toMatch(/^M200,100 L191,/)
    expect(arrow.endsWith('Z')).toBe(true)
  })
})
