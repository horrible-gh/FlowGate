import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import { apiFake } from '@testkit/network/apiFake'
import { sectionKeys, tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { mountFrame } from '@testkit/seed/features/designer/inspector/inspectorFrame'
import { SELECTIONS, selectionOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  SEQUENCE_FLOW,
  SEQUENCE_GRAPH,
  SEQUENCE_NODES,
  freeDocNode,
  serveSequenceSettings,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsServer'
import { choose } from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsScreen'
import { settle } from '@testkit/time/settle'

const { started: STARTED, pending: PENDING, root: ROOT } = SEQUENCE_NODES

const openTab = async (w: VueWrapper, label: string) => {
  await w.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').find((tab) => tab.text().startsWith(label))!.trigger('click')
  await settle(3)
}

describe('settings tab in the Frame (real registry, on a sequence Flow)', () => {
  it('a sequence step Node with a document: Settings is the tab right after Document; it reads nothing until opened', async () => {
    const { wrapper: w } = await mountFrame(selectionOf(SEQUENCE_GRAPH, STARTED.id))
    const server = serveSequenceSettings()
    expect(tabLabels(w).slice(0, 2)).toEqual(['문서', '설정'])
    expect(server.sequence.requests).toHaveLength(0)
    await openTab(w, '설정')
    expect(w.get('[data-test="inspector-settings"]').attributes('data-source')).toBe('sequence')
    expect(server.graph.requests).toHaveLength(1)
    expect(server.sequence.requests).toHaveLength(1)
  })

  it('a sequence step not started (no document): a pick is saved at once and goes through the Frame’s refresh-flow', async () => {
    const { wrapper: w } = await mountFrame(selectionOf(SEQUENCE_GRAPH, PENDING.id))
    const server = serveSequenceSettings()
    await openTab(w, '설정')
    expect(w.find('[data-test="inspector-settings"]').exists()).toBe(true)
    await choose(w, 'provider', 'aip_opus')
    expect(server.save.requests).toHaveLength(1)
    expect((w.emitted('host') ?? []).some(([intent]) => (intent as InspectorHostIntent).kind === 'refresh-flow')).toBe(true)
  })

  it('a v0.1 task Node and a v0.1 slot Node carry their settings form', async () => {
    const first = await mountFrame(selectionOf(SEQUENCE_GRAPH, STARTED.id))
    serveSequenceSettings()
    await openTab(first.wrapper, '설정')
    expect(sectionKeys(first.wrapper)).toEqual(['settings'])
    first.wrapper.unmount()
    const second = await mountFrame(selectionOf(SEQUENCE_GRAPH, PENDING.id))
    await openTab(second.wrapper, '설정')
    expect(sectionKeys(second.wrapper)).toEqual(['settings'])
  })

  it.each([
    ['graph', ['settings', 'testRunSettings'], 'card'],
    ['graphGate', ['checkSettings'], null],
    ['unassigned', ['requirementSettings'], null],
    ['conflict', [], null],
  ] as const)('the %s fixture: its settings parts, no v0.1 sequence read', async (name, parts, source) => {
    const { wrapper: w } = await mountFrame(SELECTIONS[name])
    const server = serveSequenceSettings()
    apiFake.on('GET /api/v1/flows/:flow/nodes/:node/settings', apiFake.ok({ card_kind: 'run', locked: false, fields: {} }))
    await openTab(w, '설정')
    expect(sectionKeys(w)).toEqual(parts)
    if (source) expect(w.get('[data-test="inspector-settings"]').attributes('data-source')).toBe(source)
    expect(server.sequence.requests).toHaveLength(0)
  })

  it('the empty Settings tab (a conflict Flow’s document) says nothing', async () => {
    const { wrapper: w } = await mountFrame(SELECTIONS.conflict)
    await openTab(w, '설정')
    expect(w.get('[data-test="designer-inspector-tab-state"]').text()).toBe('')
    expect(w.text()).not.toContain('실행 설정')
  })

  it('R/B, AC and WP cards on a sequence Flow: no sequence run settings; R/B and AC draw their own, WP has none', async () => {
    const card = (id: string, type: string, kind: string): FlowGraphNode => ({
      id,
      kind: kind as FlowGraphNode['kind'],
      title: type,
      state: 'done',
      docType: type,
      x: 0,
      y: 0,
      document: { docId: `${SEQUENCE_FLOW}.00${id.length}-${type}`, typeCode: type, seq: 1, title: type, docReviewStatus: 'approved', status: 'open', supersedes: [] },
      slot: { itemId: 50 + id.length, itemSeq: 1, order: 1, type, label: type, derivedStatus: 'done', protected: true, sourceWpCardId: null },
    })
    const graph: FlowGraph = { ...SEQUENCE_GRAPH, nodes: [ROOT, card('wp', 'WP', 'plan'), card('acx', 'AC', 'approval'), card('bbbb', 'B', 'requirement')] }
    const expected: Record<string, string[]> = { [ROOT.id]: ['requirementSettings'], wp: [], acx: ['checkSettings'], bbbb: ['requirementSettings'] }
    for (const node of graph.nodes) {
      const { wrapper: w } = await mountFrame(selectionOf(graph, node.id))
      const server = serveSequenceSettings()
      await openTab(w, '설정')
      expect(sectionKeys(w), node.id).toEqual(expected[node.id])
      expect(server.sequence.requests).toHaveLength(0)
      if (node.id === 'wp') expect(w.get('[data-test="designer-inspector-tab-state"]').text()).toBe('')
      w.unmount()
    }
  })

  it.each([
    ['N', 'research'],
    ['T', 'task'],
    ['D', 'design'],
    ['TS', 'test'],
  ])('a free %s document on a sequence Flow (no sequence slot) has no settings and reads nothing, without a line', async (type, kind) => {
    const free = freeDocNode(type, kind)
    const { wrapper: w } = await mountFrame(selectionOf({ ...SEQUENCE_GRAPH, nodes: [...SEQUENCE_GRAPH.nodes, free] }, free.id))
    const server = serveSequenceSettings()
    await openTab(w, '설정')
    expect(sectionKeys(w)).toEqual([])
    expect(server.sequence.requests).toHaveLength(0)
    expect(w.get('[data-test="designer-inspector-tab-state"]').text()).toBe('')
    expect(w.text()).not.toContain('v0.1 단계에 속하지 않은')
  })
})
