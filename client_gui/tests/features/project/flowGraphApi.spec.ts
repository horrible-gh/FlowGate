// Graph definition transport: the draft save, validation, confirmation and definition read,
// plus the Canvas loaders of the project store. Every request carries this tab's canvas client id.
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { CANVAS_CLIENT_ID, toFlowCanvas } from '@/features/project/flowCanvasApi'
import {
  FlowGraphApiError,
  confirmFlowGraphRevision,
  fetchFlowGraph,
  saveFlowGraphDraft,
  validateFlowGraphDraft,
} from '@/features/project/flowGraphApi'
import { useProjectStore } from '@/features/project'

const F = 'flowgate.v02.0051'

describe('draft save', () => {
  it('sends the whole draft in snake_case and answers the issued keys', async () => {
    const route = apiFake.on(`PUT /api/v1/flows/${F}/graph/draft`, apiFake.ok({
      ok: true, flow_id: F, draft_version: 4, key_map: { tmp_k1: 'gn_a3', tmp_e1: 'ge_a2' }, removed_node_keys: [], removed_edge_ids: ['ge_x'],
    }))
    const result = await saveFlowGraphDraft(F, {
      draftVersion: 3,
      nodes: [
        { nodeKey: 'gn_a2', clientKey: null, nodeType: 'document', docType: 'D', paletteItemId: 'basic_design', label: '기본설계', assignee: { kind: 'ai', providerId: 'claude-code', userId: null } },
        { nodeKey: null, clientKey: 'tmp_k1', nodeType: 'document', docType: 'T', paletteItemId: 'task', label: '구현', assignee: null },
      ],
      edges: [{ edgeId: null, clientKey: 'tmp_e1', source: 'gn_a2', target: 'tmp_k1' }],
    })
    await settle()
    expect(route.requests[0]!.body).toEqual({
      draft_version: 3,
      nodes: [
        { node_key: 'gn_a2', client_key: null, node_type: 'document', doc_type: 'D', palette_item_id: 'basic_design', label: '기본설계', assignee: { kind: 'ai', user_id: null, provider_id: 'claude-code' } },
        { node_key: null, client_key: 'tmp_k1', node_type: 'document', doc_type: 'T', palette_item_id: 'task', label: '구현', assignee: null },
      ],
      edges: [{ edge_id: null, client_key: 'tmp_e1', source: 'gn_a2', target: 'tmp_k1', condition: null }],
    })
    expect(route.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(result).toEqual({ draftVersion: 4, keyMap: { tmp_k1: 'gn_a3', tmp_e1: 'ge_a2' }, removedNodeKeys: [], removedEdgeIds: ['ge_x'] })
  })

  it('names the discarded card a new card was before its delete', async () => {
    const route = apiFake.on(`PUT /api/v1/flows/${F}/graph/draft`, apiFake.ok({ ok: true, flow_id: F, draft_version: 4, key_map: {} }))
    await saveFlowGraphDraft(F, {
      draftVersion: 3,
      nodes: [{ nodeKey: null, clientKey: 'tmp_k1', nodeType: 'document', docType: 'T', paletteItemId: null, label: 'T', assignee: null, discardedFrom: 'gn_a1' }],
      edges: [],
    })
    expect(route.requests[0]!.body).toMatchObject({ nodes: [{ client_key: 'tmp_k1', discarded_from: 'gn_a1' }] })
  })

  it('a refusal keeps the server code, params and message', async () => {
    apiFake.on(`PUT /api/v1/flows/${F}/graph/draft`, httpError(409, {
      ok: false, error: { code: 'draft_version_conflict', message: '다른 사용자가 초안을 먼저 저장했습니다.', params: { current_draft_version: 5 } },
    }))
    const error = await saveFlowGraphDraft(F, { draftVersion: 4, nodes: [], edges: [] }).catch((e) => e)
    expect(error).toBeInstanceOf(FlowGraphApiError)
    expect(error.code).toBe('draft_version_conflict')
    expect(error.status).toBe(409)
    expect(error.params).toEqual({ current_draft_version: 5 })
    expect(error.message).toBe('다른 사용자가 초안을 먼저 저장했습니다.')
    expect(error.issues).toEqual([])
  })
})

describe('validation and confirmation', () => {
  it('validation normalizes issues and the root binding preview', async () => {
    const route = apiFake.on(`POST /api/v1/flows/${F}/graph/draft/validate`, apiFake.ok({
      ok: true, flow_id: F, draft_version: 6, confirmable: false,
      issues: [{ code: 'rule_undecided', severity: 'error', rule_ref: 'Q-2', structure: 'branch', node_keys: ['gn_a2'], edge_ids: ['ge_a2', 'ge_a3'], message: '분기…' }],
      root_binding_preview: { status: 'bindable', node_key: 'gn_a1', doc_id: `${F}.0001-R`, reason: null },
    }))
    const result = await validateFlowGraphDraft(F, 6)
    await settle()
    expect(route.requests[0]!.body).toEqual({ draft_version: 6 })
    expect(route.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(result).toEqual({
      draftVersion: 6, confirmable: false,
      issues: [{ code: 'rule_undecided', ruleRef: 'Q-2', structure: 'branch', nodeKeys: ['gn_a2'], edgeIds: ['ge_a2', 'ge_a3'], message: '분기…' }],
      rootBindingPreview: { status: 'bindable', nodeKey: 'gn_a1', docId: `${F}.0001-R`, reason: null },
    })
  })

  it('confirmation answers the revision; a structure refusal carries the issues', async () => {
    const route = apiFake.on(
      `POST /api/v1/flows/${F}/graph/revisions`,
      apiFake.ok({
        ok: true, flow_id: F, revision_no: 1, confirmed_by: 'u_kim',
        ownership: { state: 'graph', sequence_root_doc_id: null, graph_revision_no: 1, assigned_at: 't' },
        root_binding: { status: 'bound', node_key: 'gn_a1', doc_id: `${F}.0001-R`, bound_at_revision_no: 1 },
        retired_node_keys: [`doc:${F}.0001-R`],
      }),
      httpError(422, {
        ok: false,
        error: {
          code: 'graph_validation_failed', message: '문제 1건',
          params: { issues: [{ code: 'root_binding_ambiguous_root', rule_ref: null, structure: null, node_keys: ['doc:a', 'doc:b'], edge_ids: [], message: 'R 2건' }] },
        },
      }),
    )
    const ok = await confirmFlowGraphRevision(F, 8, null)
    expect(ok.revisionNo).toBe(1)
    expect(ok.ownership.state).toBe('graph')
    expect(ok.rootBinding).toEqual({ status: 'bound', nodeKey: 'gn_a1', docId: `${F}.0001-R`, boundAtRevisionNo: 1 })
    const refused = await confirmFlowGraphRevision(F, 8, null).catch((e) => e)
    expect(refused.code).toBe('graph_validation_failed')
    expect(refused.issues).toEqual([{ code: 'root_binding_ambiguous_root', ruleRef: null, structure: null, nodeKeys: ['doc:a', 'doc:b'], edgeIds: [], message: 'R 2건' }])
    await settle()
    expect(route.requests.map((r) => r.body)).toEqual([
      { draft_version: 8, base_revision_no: null },
      { draft_version: 8, base_revision_no: null },
    ])
    expect(route.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
  })

  it('reads the definition (draft, latest revision, policies)', async () => {
    const route = apiFake.on(`GET /api/v1/flows/${F}/graph`, apiFake.ok({
      ok: true, flow_id: F, ownership: { state: 'graph', graph_revision_no: 2 },
      draft: null,
      latest_revision: { revision_no: 2, nodes: [{ node_key: 'gn_r', node_type: 'document', doc_type: 'R', palette_item_id: null, label: '요구', assignee: null }], edges: [] },
      policies: { start_node: 'undecided' },
    }))
    const def = await fetchFlowGraph(F)
    await settle()
    expect(route.requests[0]!.query).toEqual({})
    expect(route.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(def.latestRevision).toEqual({ revisionNo: 2, nodes: [{ nodeKey: 'gn_r', nodeType: 'document', docType: 'R', paletteItemId: null, label: '요구', assignee: null }], edges: [] })
    expect(def.draft).toBeNull()
    expect(def.policies).toEqual({ start_node: 'undecided' })
  })
})

describe('Canvas Graph blocks and store loaders', () => {
  it('normalizes view, graph and graph_node', () => {
    const canvas = toFlowCanvas({
      flow_id: F, ownership: { state: 'unassigned' }, projection: 'documents',
      view: { mode: 'draft', revision_no: null, draft_version: 3 },
      graph: { draft: { draft_version: 3, base_revision_no: null, updated_at: 't', updated_by: 'u_kim', confirmable: true, blocked_reason: null }, latest_revision_no: null, root_binding: null },
      nodes: [{
        node_key: 'gn_a1', identity_source: 'graph_node', origin: 'draft_node', kind: 'requirement', doc_type: 'R', title: '요구 시작', state: 'draft',
        position: { x: 0, y: 320, source: 'saved' }, editable: { move: true, structure: true }, document: null, slot: null,
        graph_node: { node_type: 'document', label: '요구 시작', palette_item_id: null, assignee: null, root_bound: false },
      }],
      edges: [], external_relations: [], viewport: null, identity: {}, collapsed: {},
    })
    expect(canvas.view).toEqual({ mode: 'draft', revisionNo: null, draftVersion: 3 })
    expect(canvas.graph?.draft).toEqual({ draftVersion: 3, baseRevisionNo: null, updatedAt: 't', updatedBy: 'u_kim', confirmable: true, blockedReason: null })
    expect(canvas.nodes[0].graphNode).toEqual({ nodeType: 'document', label: '요구 시작', paletteItemId: null, assignee: null, rootBound: false })
  })

  it('the store loaders reach the Graph API and pass the Canvas view', async () => {
    setActivePinia(createPinia())
    const store = useProjectStore()
    const canvas = apiFake.on(`GET /api/v1/flows/${F}/canvas`, apiFake.ok({ flow_id: F, ownership: {}, nodes: [], edges: [] }))
    apiFake.on(`POST /api/v1/flows/${F}/graph/draft/validate`, apiFake.ok({ draft_version: 1, confirmable: true, issues: [] }))
    apiFake.on(`PUT /api/v1/flows/${F}/graph/draft`, apiFake.ok({ draft_version: 1, key_map: {} }))
    await store.loadFlowCanvas(F, 'draft')
    await store.loadFlowCanvas(F)
    expect((await store.validateFlowGraphDraft(F, 1)).confirmable).toBe(true)
    expect((await store.saveFlowGraphDraft(F, { draftVersion: 0, nodes: [], edges: [] })).draftVersion).toBe(1)
    await settle()
    expect(canvas.requests.map((r) => r.query)).toEqual([{ view: 'draft' }, {}])
    expect(canvas.requests.map((r) => r.headers['x-canvas-client-id'])).toEqual([CANVAS_CLIENT_ID, CANVAS_CLIENT_ID])
  })
})
