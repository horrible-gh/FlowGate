import { describe, expect, it } from 'vitest'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import aiRegistration from '@/features/designer/inspector/features/ai/register'
import settingsRegistration from '@/features/designer/inspector/features/settings/register'
import { createInspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, clickTab, tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { aiTabServer } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { mountFrame } from '@testkit/seed/features/designer/inspector/inspectorFrame'
import { settle } from '@testkit/time/settle'

const node: FlowGraphNode = {
  id: 'gn_1',
  kind: 'task',
  title: 'card',
  x: 0,
  y: 0,
  docType: 'T',
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: '', assignee: null, rootBound: false },
}
const graph: FlowGraph = { flowId: 'f', nodes: [node], edges: [], ownership: 'graph', viewMode: 'draft' }
const selectionOf = (selected: FlowGraphNode) => ({ projectId: 'p', graph, node: selected })

describe('DesignerInspector AI tab', () => {
  it('draws the AI tab after settings on a card with run settings and falls back to documents on a root card, writing nothing', async () => {
    const registry = createInspectorRegistry({
      './features/ai/register.ts': { default: aiRegistration },
      './features/settings/register.ts': { default: settingsRegistration },
    })
    const { wrapper } = await mountFrame(selectionOf(node), { registry })
    // The Frame answers its own reads with "not found"; the settings of the card are answered from here on.
    const server = aiTabServer()
    expect(tabLabels(wrapper)).toEqual(['문서', '설정', 'AI', 'Q&A'])
    await clickTab(wrapper, 'AI')
    await settle(2)
    expect(byTest(wrapper, 'designer-inspector-body').attributes('data-tab')).toBe('ai')
    expect(wrapper.find('[data-test="inspector-ai"]').exists()).toBe(true)
    expect(server.reads().length).toBeGreaterThan(0)

    const root: FlowGraphNode = { ...node, definition: { ...node.definition!, docType: 'R' } }
    await wrapper.setProps({ selection: selectionOf(root) })
    await settle(2)
    expect(tabLabels(wrapper)).toEqual(['문서', 'Q&A'])
    expect(byTest(wrapper, 'designer-inspector-body').attributes('data-tab')).toBe('documents')
    expect(wrapper.find('[data-test="inspector-ai"]').exists()).toBe(false)
    expect(apiFake.requests.filter((request) => request.method !== 'GET')).toEqual([])
    expect(apiFake.requests.some((request) => request.path === '/api/v1/me/ai-roles')).toBe(false)
  })
})
