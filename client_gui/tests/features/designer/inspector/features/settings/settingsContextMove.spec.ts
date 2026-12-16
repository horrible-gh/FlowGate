import { describe, expect, it } from 'vitest'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import AiTab from '@/features/designer/inspector/features/ai/AiTab.vue'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  cardSettingsServer,
  type SettingsContext,
  type SettingsWriteBody,
} from '@testkit/seed/features/designer/inspector/features/settings/cardSettingsServer'

// A card placed in another tab moves the draft version of the Flow this tab shows, so the selected card's settings context
// moves with it. The AI tab keeps its rows drawn while the card is read again, and a change made meanwhile goes out with the
// context of the new read. Another card still starts from nothing.

const node: FlowGraphNode = {
  id: 'gn_a',
  kind: 'task',
  title: 'A',
  docType: 'T',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'A', assignee: null, rootBound: false },
}
const graph = (version: number): FlowGraph => ({ flowId: 'f', nodes: [node], edges: [], ownership: 'graph', viewMode: 'draft', draft: { version } }) as FlowGraph
const target = (version: number, selected = node): InspectorTarget => toInspectorTarget({ projectId: 'p', graph: graph(version), node: selected })!
const contextOf = (version: number): SettingsContext => ({ run_id: null, graph_revision_no: null, draft_version: version })

const REVIEW_COUNT = '[data-test="inspector-run-settings-review_count"]'
const ROLES = ['instruction', 'execution', 'review']
const ALL = { roles: ROLES, count: true }

const rows = (w: Awaited<ReturnType<typeof open>>) => ({
  roles: ROLES.filter((role) => w.find(`[data-role="${role}"] select`).exists()),
  count: w.find(REVIEW_COUNT).exists(),
})
const valueOf = (w: Awaited<ReturnType<typeof open>>, selector: string) => (w.get(selector).element as HTMLSelectElement).value

async function open(selected = target(7)) {
  installInspectorFeatureMessages()
  const { wrapper } = await mountApp(AiTab, { props: { target: selected } })
  await settle(2)
  return wrapper
}

describe('AI tab when another tab moves the settings context', () => {
  it('keeps the AI rows and their values drawn while the card is read again under the new context', async () => {
    const server = cardSettingsServer(contextOf(7))
    const w = await open()
    expect(rows(w)).toEqual(ALL)
    await w.get('[data-role="execution"] select').setValue('assigned:b')
    await settle(2)

    server.raw.context = contextOf(8)
    server.holdReads()
    await w.setProps({ target: target(8) })
    await settle(2)
    expect(server.reads().at(-1)).toEqual({ path: '/api/v1/flows/f/nodes/gn_a/settings', context: contextOf(8) })
    expect(server.heldReads()).toBe(1)
    // Before: every AI row was gone until the read came back.
    expect(rows(w)).toEqual(ALL)
    expect(valueOf(w, '[data-role="execution"] select')).toBe('assigned:b')
    expect(valueOf(w, REVIEW_COUNT)).toBe('1')

    server.releaseRead()
    await settle(2)
    expect(rows(w)).toEqual(ALL)
    expect(valueOf(w, '[data-role="execution"] select')).toBe('assigned:b')
  })

  it('waits for the running read with a change made meanwhile and sends it with the new context', async () => {
    const server = cardSettingsServer(contextOf(7))
    const w = await open()
    server.raw.context = contextOf(8)
    server.holdReads()
    await w.setProps({ target: target(8) })
    await settle(2)
    await w.get(REVIEW_COUNT).setValue('3')
    await settle(2)
    // Not sent with the old draft version.
    expect(server.writes()).toHaveLength(0)
    expect(valueOf(w, REVIEW_COUNT)).toBe('3')

    server.releaseRead()
    await settle(2)
    expect(server.writes()).toHaveLength(1)
    expect(server.writes()[0]!.body).toMatchObject({ field: 'review_count', value: 3, expected_context: contextOf(8), expected_settings_version: 4 })
    expect(server.raw.fields.review_count!.value).toBe(3)
    expect(w.find(REVIEW_COUNT).exists()).toBe(true)
    expect(valueOf(w, REVIEW_COUNT)).toBe('3')
    expect(w.html()).not.toContain('gate_context_changed')
  })

  it('keeps the value of a change already waiting for its answer when the context moves and shows its answer', async () => {
    const server = cardSettingsServer(contextOf(7))
    const w = await open()
    server.holdNextWrite()
    await w.get('[data-role="review"] select').setValue('assigned:b')
    await settle(2)
    expect(server.writes()).toHaveLength(1)
    expect((server.writes()[0]!.body as SettingsWriteBody).expected_context).toEqual(contextOf(7))
    server.raw.context = contextOf(8)
    server.holdReads()
    await w.setProps({ target: target(8) })
    await settle(2)
    expect(valueOf(w, '[data-role="review"] select')).toBe('assigned:b')
    server.releaseWrite()
    await settle(2)
    server.releaseRead()
    await settle(2)
    expect(rows(w)).toEqual(ALL)
    expect(valueOf(w, '[data-role="review"] select')).toBe('assigned:b')
  })

  it('starts another card from nothing until its own answer comes', async () => {
    const server = cardSettingsServer(contextOf(7))
    const w = await open()
    server.holdReads()
    await w.setProps({ target: target(7, { ...node, id: 'gn_b' }) })
    await settle(2)
    expect(server.reads().at(-1)?.path).toBe('/api/v1/flows/f/nodes/gn_b/settings')
    expect(rows(w)).toEqual({ roles: [], count: false })
    server.releaseRead()
    await settle(2)
    expect(rows(w)).toEqual(ALL)
  })
})
