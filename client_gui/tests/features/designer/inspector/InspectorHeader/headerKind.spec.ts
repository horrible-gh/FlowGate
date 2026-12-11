import { describe, expect, it } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import type { FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { flowNodeKindDisplay, flowNodeKindView } from '@/features/palette/flowNodeKinds'
import { mountApp } from '@testkit/mount/mountApp'
import { selectionOf, targetOf, UNASSIGNED_GRAPH, UNASSIGNED_REQ_NODE } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const B_NODE: FlowGraphNode = {
  ...UNASSIGNED_REQ_NODE,
  id: 'doc:flowgate.v02.0050.0001-B',
  docType: 'B',
  document: { ...UNASSIGNED_REQ_NODE.document!, docId: 'flowgate.v02.0050.0001-B', typeCode: 'B' },
}

function mountCard(node: FlowGraphNode, title = node.title) {
  const data: FlowGateNodeData = { kind: node.kind, docType: node.docType, title, state: node.state, selected: false }
  return mountApp(FlowNodeCard, { props: { id: node.id, data }, stubs: { Handle: true } })
}

describe('one kind display for the Canvas card head and the header', () => {
  it.each([
    ['R', UNASSIGNED_REQ_NODE, '요구사항', '#3b82f6'],
    ['B', B_NODE, '버그', '#ef4444'],
  ] as const)('shows a %s root with the same name, glyph and accent on the card head and in the header', async (_type, node, name, accent) => {
    const card = (await mountCard(node)).wrapper
    const header = (await mountApp(InspectorHeader, { props: { target: targetOf(selectionOf({ ...UNASSIGNED_GRAPH, nodes: [node] }, node.id)) } })).wrapper
    expect(card.get('[data-test="designer-canvas-node-kind"]').text()).toBe(name)
    expect(header.get('[data-test="designer-inspector-kind"]').text()).toBe(name)
    expect(card.get('.flow-node-icon path').attributes('d')).toBe(header.get('.inspector-header-icon path').attributes('d'))
    const cardEl = card.get('[data-test="designer-canvas-node"]')
    expect((cardEl.element as HTMLElement).style.getPropertyValue('--flow-node-accent')).toBe(accent)
    expect((header.get('[data-test="designer-inspector-header"]').element as HTMLElement).style.getPropertyValue('--inspector-kind-accent')).toBe(accent)
    // The key stays the requirement kind on both.
    expect(cardEl.attributes('data-kind')).toBe('requirement')
    expect(header.get('[data-test="designer-inspector-header"]').attributes('data-kind')).toBe('requirement')
  })

  it('hides a card title that only repeats the bug name and shows its own title', async () => {
    expect((await mountCard(B_NODE, '버그')).wrapper.find('[data-test="designer-canvas-node-title"]').exists()).toBe(false)
    expect((await mountCard(B_NODE, '로그인 실패')).wrapper.get('[data-test="designer-canvas-node-title"]').text()).toBe('로그인 실패')
  })

  it('maps kind and document type to a name key, glyph and accent, and turns only a requirement Node into a bug', () => {
    expect(flowNodeKindView('requirement', 'B')).toMatchObject({ key: 'requirement', labelKey: 'gui.designer.inspector.header.kind_bug', accent: '#ef4444' })
    expect(flowNodeKindView('requirement', ' b ').labelKey).toBe('gui.designer.inspector.header.kind_bug')
    expect(flowNodeKindView('requirement', 'R')).toEqual({ ...flowNodeKindDisplay('requirement'), labelKey: 'gui.designer.center.node_kinds.requirement' })
    expect(flowNodeKindView('requirement', null).labelKey).toBe('gui.designer.center.node_kinds.requirement')
    expect(flowNodeKindView('requirement', 'B').icon).not.toBe(flowNodeKindDisplay('requirement').icon)
    expect(flowNodeKindView('task', 'B')).toEqual({ ...flowNodeKindDisplay('task'), labelKey: 'gui.designer.center.node_kinds.task' })
    expect(flowNodeKindView('design', 'D').labelKey).toBe('gui.designer.palette.items.basic_design')
  })
})
