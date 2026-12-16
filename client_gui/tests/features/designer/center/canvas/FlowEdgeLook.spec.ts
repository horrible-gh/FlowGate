import type { GraphNode } from '@testkit/seed/features/designer/vueFlowAccess'
import { describe, expect, it } from 'vitest'
import { shallowRef } from 'vue'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import FlowEdgePath from '@/features/designer/center/canvas/FlowEdgePath.vue'

const props = { id: 'e1', sourceX: 0, sourceY: 0, targetX: 200, targetY: 40 }

/** The edge drawn alone in an svg; `extra` sets its props. */
async function mountEdge(extra: Record<string, unknown>) {
  const { wrapper } = await mountApp({
    components: { FlowEdgePath },
    template: '<svg><FlowEdgePath v-bind="p" /></svg>',
    data: () => ({ p: { ...props, ...extra } }),
  })
  return wrapper
}

describe('FlowEdgePath look', () => {
  it('draws progressed and pending edges apart, and every edge has a hit line', async () => {
    const progressed = (await mountEdge({ progressed: true })).get('[data-test="designer-canvas-edge"]')
    expect(progressed.attributes('data-progress')).toBe('progressed')
    expect(progressed.classes()).toContain('flow-edge-progressed')
    const pending = (await mountEdge({})).get('[data-test="designer-canvas-edge"]')
    expect(pending.attributes('data-progress')).toBe('pending')
    expect(pending.classes()).toContain('flow-edge-pending')
    expect(pending.find('[data-test="designer-canvas-edge-hit"]').exists()).toBe(true)
  })

  it('shows the remove button only on a selected deletable edge, and a lock note on a selected progressed edge', async () => {
    const plain = await mountEdge({ deletable: true })
    expect(plain.find('[data-test="designer-canvas-edge-remove"]').exists()).toBe(false)

    const w = await mountEdge({ selected: true, deletable: true, editable: true })
    const edge = w.get('[data-test="designer-canvas-edge"]')
    expect([edge.attributes('data-selected'), edge.attributes('data-deletable')]).toEqual(['true', 'true'])
    const button = w.get('[data-test="designer-canvas-edge-remove"]')
    expect(button.attributes('aria-label')).toBe('연결선 삭제')
    await button.trigger('click')
    expect(w.findComponent(FlowEdgePath).emitted('remove')).toHaveLength(1)

    const locked = await mountEdge({ selected: true, progressed: true, editable: true, deletable: false })
    expect(locked.get('[data-test="designer-canvas-edge"]').attributes('data-deletable')).toBe('false')
    expect(locked.find('[data-test="designer-canvas-edge-remove"]').exists()).toBe(false)
    expect(locked.get('[data-test="designer-canvas-edge-locked"] title').text()).toBe('이미 진행된 연결선은 삭제할 수 없습니다')
  })

  it('draws a reference relation as one kind of line, with no dashed reference look', async () => {
    const edge = (await mountEdge({ edgeClass: 'reference' })).get('[data-test="designer-canvas-edge"]')
    expect(edge.classes()).not.toContain('flow-edge-reference')
  })

  it('names a reported problem on hover', async () => {
    const w = await mountEdge({ issue: true, issueText: '합류 규칙 미정' })
    expect(w.get('[data-test="designer-canvas-edge"]').classes()).toContain('flow-edge-issue')
    expect(w.get('[data-test="designer-canvas-edge"] > title').text()).toBe('합류 규칙 미정')
    expect((await mountEdge({ issueText: 'x' })).find('[data-test="designer-canvas-edge"] > title').exists()).toBe(false)
  })

  it('draws between the facing sides of its two nodes and follows a moved node', async () => {
    const graphNode = (id: string, x: number, y: number) =>
      ({ id, computedPosition: { x, y, z: 0 }, dimensions: { width: 0, height: 0 } }) as unknown as GraphNode
    const { wrapper } = await mountApp({
      components: { FlowEdgePath },
      template: '<svg><FlowEdgePath id="e" :source-x="0" :source-y="0" :target-x="1" :target-y="1" :source-node="a" :target-node="b" /></svg>',
      setup(_props, { expose }) {
        const a = graphNode('a', 0, 0)
        const b = shallowRef(graphNode('b', 40, 300))
        expose({ b })
        return { a, b }
      },
    })
    const edge = () => wrapper.get('[data-test="designer-canvas-edge"]')
    expect([edge().attributes('data-source-side'), edge().attributes('data-target-side')]).toEqual(['bottom', 'top'])
    expect(edge().get('[data-test="designer-canvas-edge-path"]').attributes('d')).toMatch(/^M88,108 L/)
    // The arrow tip sits on the target's top middle and points down into it.
    expect(edge().get('[data-test="designer-canvas-edge-arrow"]').attributes('d')).toMatch(/^M128,300 L123,291 L133,291 Z$/)
    exposed<{ b: GraphNode }>(wrapper).b = graphNode('b', 400, 20)
    await settle()
    expect([edge().attributes('data-source-side'), edge().attributes('data-target-side')]).toEqual(['right', 'left'])
    expect(edge().get('[data-test="designer-canvas-edge-path"]').attributes('d')).toMatch(/^M176,54 L/)
    expect(edge().get('[data-test="designer-canvas-edge-arrow"]').attributes('d')).toMatch(/^M400,74 L391,/)
  })
})
