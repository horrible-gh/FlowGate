import { describe, expect, it } from 'vitest'
import type { Component } from 'vue'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import AiTab from '@/features/designer/inspector/features/ai/AiTab.vue'
import { cardSettingsDisabledReason } from '@/features/designer/inspector/features/settings/cardSettingsModel'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  cardSettingsServer,
  type SettingsContext,
  type SettingsWriteBody,
} from '@testkit/seed/features/designer/inspector/features/settings/cardSettingsServer'

const CONTEXT: SettingsContext = { run_id: 'run_1', graph_revision_no: 1, draft_version: null }
const SETTINGS_PATH = '/api/v1/flows/f/nodes/gn_a/settings'
const REVIEW_COUNT = '[data-test="inspector-run-settings-review_count"]'

const node: FlowGraphNode = {
  id: 'gn_a',
  kind: 'task',
  title: 'A',
  docType: 'T',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'A', assignee: null, rootBound: false },
  nodeRun: { status: 'review', nodeRunning: false, openedAt: null, finishedAt: null, resultDocId: null },
}
const graph: FlowGraph = {
  flowId: 'f',
  nodes: [node],
  edges: [],
  ownership: 'graph',
  viewMode: 'revision',
  viewRevisionNo: 1,
  run: { runId: 'run_1', status: 'idle', revisionNo: 1 },
}

type GraphChange = Partial<FlowGraph>
const target = (extra: GraphChange = {}, selected = node): InspectorTarget => toInspectorTarget({ projectId: 'p', graph: { ...graph, ...extra }, node: selected })!

async function open(component: Component = AiTab, selected: InspectorTarget = target()) {
  installInspectorFeatureMessages()
  const { wrapper } = await mountApp(component, { props: { target: selected } })
  await settle(2)
  return wrapper
}

const selectOf = (w: Awaited<ReturnType<typeof open>>, selector: string) => w.get(selector).element as HTMLSelectElement
const sentBodies = (writes: Array<{ body: unknown }>) => writes.map((request) => request.body as SettingsWriteBody)

describe('card settings capability', () => {
  it('keeps the revision protection of the document commands and leaves the settings capability to the server', () => {
    expect(target().readOnly).toBe('revision')
    expect(target().settingsReadOnly).toBeNull()
    expect(target().settingsContext).toEqual(CONTEXT)
    // The view never turns the card's settings off; the server's capability decides.
    expect(target({ viewRevisionNo: 0 }).settingsReadOnly).toBeNull()
    expect(target({ run: undefined }).settingsReadOnly).toBeNull()
    expect(target({ run: { runId: 'run_1', status: 'idle' } }).settingsReadOnly).toBeNull()
    expect(target({ viewMode: 'draft' }).readOnly).toBeNull()
    expect(target({ viewMode: 'draft' }).settingsReadOnly).toBeUndefined()
    expect(target({ ownership: 'conflict' }).settingsReadOnly).toBe('conflict')
    expect(cardSettingsDisabledReason({ readOnly: 'revision', settingsReadOnly: null, placing: false, read: true, locked: false, blocked: null })).toBeNull()
    expect(cardSettingsDisabledReason({ readOnly: 'revision', placing: false, read: true, locked: false, blocked: null })).toBe('reason.read_only_revision')
  })

  it('writes three roles and the review count with the context and version, then reads again on a remount and a reselection', async () => {
    const server = cardSettingsServer(CONTEXT)
    let w = await open()
    for (const role of ['instruction', 'execution', 'review']) {
      expect(w.get(`[data-role="${role}"] select`).attributes('disabled')).toBeUndefined()
      await w.get(`[data-role="${role}"] select`).setValue('assigned:b')
      await settle(2)
    }
    await w.get(REVIEW_COUNT).setValue('3')
    await settle(2)
    const bodies = sentBodies(server.writes())
    expect(bodies.map((body) => body.field)).toEqual(['instruction_role', 'execution_role', 'review_role', 'review_count'])
    expect(bodies.map((body) => body.expected_context)).toEqual([CONTEXT, CONTEXT, CONTEXT, CONTEXT])
    expect(bodies.map((body) => body.expected_settings_version)).toEqual([4, 5, 6, 7])
    expect(server.raw.settings_version).toBe(8)

    w.unmount()
    w = await open()
    expect(selectOf(w, '[data-role="execution"] select').value).toBe('assigned:b')
    expect(selectOf(w, REVIEW_COUNT).value).toBe('3')
    await w.setProps({ target: target({}, { ...node, id: 'gn_b' }) })
    await settle(2)
    await w.setProps({ target: target() })
    await settle(2)
    expect(server.writes()).toHaveLength(4)
    expect(server.reads()).toContainEqual({ path: SETTINGS_PATH, context: CONTEXT })
  })

  it('opens the instruction settings in an older revision view too because the server decides', async () => {
    const server = cardSettingsServer(CONTEXT)
    const w = await open(SettingsTab)
    expect(w.get('[data-test="settings-instruction-switch"] button').attributes('disabled')).toBeUndefined()
    await w.setProps({ target: target({ viewRevisionNo: 0 }) })
    await settle(2)
    expect(w.get('[data-test="settings-instruction-switch"] button').attributes('disabled')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it.each([
    ['draft view', { viewMode: 'draft', draft: { version: 7 } } as GraphChange, { run_id: 'run_1', graph_revision_no: null, draft_version: 7 }],
    ['older revision view', { viewRevisionNo: 0 } as GraphChange, { run_id: 'run_1', graph_revision_no: 0, draft_version: null }],
    ['newer revision view', { viewRevisionNo: 2 } as GraphChange, { run_id: 'run_1', graph_revision_no: 2, draft_version: null }],
    ['no Canvas run', { run: undefined } as GraphChange, { run_id: null, graph_revision_no: 1, draft_version: null }],
  ])('%s: keeps the AI tab on and sends back the context the server answered', async (_label, extra, screen) => {
    const server = cardSettingsServer(CONTEXT)
    const selected = target(extra)
    expect(selected.settingsContext).toEqual(screen)
    const w = await open(AiTab, selected)
    expect(server.reads()).toContainEqual({ path: SETTINGS_PATH, context: screen })
    for (const role of ['instruction', 'execution', 'review']) expect(w.get(`[data-role="${role}"] select`).attributes('disabled')).toBeUndefined()
    await w.get('[data-role="execution"] select').setValue('assigned:b')
    await settle(2)
    await w.get(REVIEW_COUNT).setValue('3')
    await settle(2)
    expect(server.writes()).toHaveLength(2)
    // The server refuses a write under another context, so the answered one went back.
    expect(sentBodies(server.writes()).map((body) => body.expected_context)).toEqual([CONTEXT, CONTEXT])
    expect(server.raw.fields.review_count!.value).toBe(3)
    expect(server.raw.ai_roles.roles.execution!.selected).toEqual({ kind: 'assigned', provider_id: 'b' })
  })

  it('does not hold a card the server answered as editable while the Canvas run status is unconfirmed', async () => {
    const server = cardSettingsServer(CONTEXT)
    const w = await open(AiTab, { ...target(), editLock: 'unknown' as const })
    expect(w.get('[data-role="execution"] select').attributes('disabled')).toBeUndefined()
    await w.get(REVIEW_COUNT).setValue('2')
    await settle(2)
    expect(server.writes()).toHaveLength(1)
  })

  it.each(['locked', 'nodeRunning', 'conflict'])('refuses %s writes', async (reason) => {
    const server = cardSettingsServer(CONTEXT)
    if (reason === 'locked') {
      server.raw.locked = true
      server.raw.node_running = true
      server.raw.settings_capability = { editable: false, reason: 'node_settings_locked' }
    }
    const selected =
      reason === 'nodeRunning'
        ? { ...target(), nodeRun: { ...node.nodeRun!, nodeRunning: true } }
        : reason === 'conflict'
          ? target({ ownership: 'conflict' })
          : target()
    const w = await open(AiTab, selected)
    const selects = w.findAll('[data-role] select')
    expect(selects).toHaveLength(3)
    expect(selects.every((item) => item.attributes('disabled') !== undefined)).toBe(true)
    expect(server.writes()).toHaveLength(0)
  })

  it('does not lock an inactive card because another branch runs', async () => {
    const server = cardSettingsServer(CONTEXT)
    const w = await open(AiTab, target({ run: { runId: 'run_1', status: 'running', revisionNo: 1, runningExecutionCount: 1 } }))
    expect(w.get('[data-role="execution"] select').attributes('disabled')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it('lets a test card change settings by the settings capability while its document commands stay revision protected', async () => {
    const server = cardSettingsServer(CONTEXT)
    server.raw.card_kind = 'test'
    // The test card tabs read the card's scenario while they open; the card has none yet.
    apiFake.on('GET /api/v1/flows/:flow/nodes/:node/test-scenario', apiFake.ok({ ok: true, scenario: null }))
    const selected = target({}, { ...node, docType: 'TS', definition: { ...node.definition!, docType: 'TS' } })
    const w = await open(AiTab, selected)
    expect(w.get('[data-role="execution"] select').attributes('disabled')).toBeUndefined()
  })
})
