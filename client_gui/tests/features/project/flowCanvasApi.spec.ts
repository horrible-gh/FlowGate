import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { CANVAS_CLIENT_ID, fetchFlowCanvas, saveFlowCanvasLayout } from '@/features/project/flowCanvasApi'
import { useProjectStore } from '@/features/project'

const RAW = {
  ok: true,
  server_ts: '2026-10-08T05:31:02.007+00:00',
  flow_id: 'flowgate.v02.0048',
  project_id: 'flowgate',
  ownership: { state: 'v01', sequence_root_doc_id: 'flowgate.v02.0048.0001-R', graph_revision_no: null, assigned_at: null },
  projection: 'sequence',
  view: null,
  graph: { draft: null, latest_revision_no: null, root_binding: null },
  nodes: [
    {
      node_key: 'doc:flowgate.v02.0048.0001-R', identity_source: 'document', origin: 'document',
      kind: 'requirement', doc_type: 'R', title: 'Explorer 정렬 개선', state: 'in_progress',
      position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false },
      document: { doc_id: 'flowgate.v02.0048.0001-R', type_code: 'R', seq: 1, title: 'Explorer 정렬 개선', doc_review_status: 'wf_in_progress', status: 'open', supersedes: [] },
      slot: null, graph_node: null, node_run: null,
    },
    {
      node_key: 'slot_q7m2x1', identity_source: 'sequence_slot', origin: 'sequence_slot',
      kind: 'design', doc_type: 'D', title: '정렬 기본설계', state: 'draft',
      position: { x: 780, y: 0, source: 'auto' }, editable: { move: true, structure: false },
      document: null,
      slot: { item_id: 4820, item_seq: 5, order: 3, type: 'D', label: '정렬 기본설계', derived_status: 'pending', protected: false, source_wp_card_id: 'c_k0dtcr9pq80j' },
      graph_node: null, node_run: null,
    },
  ],
  edges: [{ edge_id: 'seq:doc:flowgate.v02.0048.0001-R>slot_q7m2x1', edge_class: 'execution', origin: 'sequence', source: 'doc:flowgate.v02.0048.0001-R', target: 'slot_q7m2x1', relation: null, condition: null, editable: false }],
  external_relations: [{ node_key: 'slot_q7m2x1', relation: 'triggered_by', other_doc_id: 'x.0001-D', other_flow_id: 'x', other_title: 'Other' }],
  viewport: { x: -40, y: 12, zoom: 0.85 },
  run: null,
  identity: { sequence_tag: 'seq12-r9-i3', rematched: true, retired_node_keys: ['slot_old'] },
  collapsed: { applied: ['memo'], ignored_keys: ['archive'], hidden_counts: { memo: 1 } },
}

const CANVAS_ROUTE = 'GET /api/v1/flows/:flow/canvas'

describe('fetchFlowCanvas', () => {
  it('reads GET /api/v1/flows/{id}/canvas and normalizes to camelCase', async () => {
    apiFake.on(CANVAS_ROUTE, apiFake.ok(RAW))
    const canvas = await fetchFlowCanvas('flowgate.v02.0048')
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'GET', path: '/api/v1/flows/flowgate.v02.0048/canvas' })
    expect(apiFake.requests[0].query).toEqual({})
    expect(apiFake.requests[0].headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(canvas.ownership).toEqual({ state: 'v01', sequenceRootDocId: 'flowgate.v02.0048.0001-R', graphRevisionNo: null, assignedAt: null })
    expect(canvas.nodes[0]).toEqual({
      nodeKey: 'doc:flowgate.v02.0048.0001-R', identitySource: 'document', origin: 'document', kind: 'requirement',
      docType: 'R', title: 'Explorer 정렬 개선', state: 'in_progress', position: { x: 0, y: 0, source: 'saved' },
      editable: { move: true, structure: false },
      document: { docId: 'flowgate.v02.0048.0001-R', typeCode: 'R', seq: 1, title: 'Explorer 정렬 개선', docReviewStatus: 'wf_in_progress', status: 'open', supersedes: [] },
      slot: null,
      graphNode: null,
    })
    // No Graph definition is shown on a v0.1 Flow.
    expect(canvas.view).toBeNull()
    expect(canvas.graph).toEqual({ draft: null, latestRevisionNo: null, rootBinding: null })
    expect(canvas.nodes[1].slot).toEqual({
      itemId: 4820, itemSeq: 5, order: 3, type: 'D', label: '정렬 기본설계', derivedStatus: 'pending', protected: false, sourceWpCardId: 'c_k0dtcr9pq80j',
    })
    expect(canvas.edges[0]).toEqual({
      edgeId: 'seq:doc:flowgate.v02.0048.0001-R>slot_q7m2x1', edgeClass: 'execution', origin: 'sequence',
      source: 'doc:flowgate.v02.0048.0001-R', target: 'slot_q7m2x1', relation: null, editable: false,
    })
    expect(canvas.externalRelations).toEqual([{ nodeKey: 'slot_q7m2x1', relation: 'triggered_by', otherDocId: 'x.0001-D', otherFlowId: 'x', otherTitle: 'Other' }])
    expect(canvas.viewport).toEqual({ x: -40, y: 12, zoom: 0.85 })
    expect(canvas.identity).toEqual({ sequenceTag: 'seq12-r9-i3', rematched: true, retiredNodeKeys: ['slot_old'] })
    expect(canvas.collapsed).toEqual({ applied: ['memo'], ignoredKeys: ['archive'], hiddenCounts: { memo: 1 } })
  })

  it('keeps the approval the server made itself on the node run, only when sent', async () => {
    const nodeRun = { status: 'done', opened_at: null, finished_at: null, result_doc_id: null }
    const judged = { doc_id: 'flowgate.v02.0048.0003-TS', revision_no: 0 }
    apiFake.on(CANVAS_ROUTE, apiFake.ok({ ...RAW, nodes: [
      { ...RAW.nodes[0], node_run: { ...nodeRun, judged_approval: judged } }, { ...RAW.nodes[1], node_run: nodeRun }] }))
    const canvas = await fetchFlowCanvas('f')
    expect(canvas.nodes[0].nodeRun).toMatchObject({ judgedApproval: judged })
    expect(canvas.nodes[1].nodeRun).not.toHaveProperty('judgedApproval')
  })

  it('keeps the shown type of the start card beside its stored one, only when sent', async () => {
    apiFake.on(CANVAS_ROUTE, apiFake.ok({ ...RAW, nodes: [{ ...RAW.nodes[0], display_doc_type: 'B' }, RAW.nodes[1]] }))
    const canvas = await fetchFlowCanvas('f')
    expect(canvas.nodes[0]).toMatchObject({ docType: 'R', displayDocType: 'B' })
    expect(canvas.nodes[1]).not.toHaveProperty('displayDocType')
  })

  it('treats a broken viewport as none and keeps open keys untouched', async () => {
    apiFake.on(CANVAS_ROUTE, apiFake.ok({ ...RAW, viewport: { x: 0, y: 0, zoom: 0 }, nodes: [{ ...RAW.nodes[0], kind: 'future_kind', state: 'future_state' }] }))
    const canvas = await fetchFlowCanvas('f')
    expect(canvas.viewport).toBeNull()
    expect([canvas.nodes[0].kind, canvas.nodes[0].state]).toEqual(['future_kind', 'future_state'])
  })

  it('sends the collapse groups as one comma-separated query next to the view', async () => {
    apiFake.on(CANVAS_ROUTE, apiFake.ok(RAW))
    await fetchFlowCanvas('f', undefined, ['conversation'])
    await fetchFlowCanvas('f', 'draft', ['conversation', 'memo'])
    await fetchFlowCanvas('f', undefined, [])
    setActivePinia(createPinia())
    await useProjectStore().loadFlowCanvas('f', 'revision', ['conversation'])
    await settle()
    const canvasGet = 'GET /api/v1/flows/f/canvas'
    expect(apiFake.sequence()).toEqual([canvasGet, canvasGet, canvasGet, canvasGet])
    expect(apiFake.requests.map((request) => request.query)).toEqual([
      { collapse: 'conversation' },
      { view: 'draft', collapse: 'conversation,memo' },
      {},
      { view: 'revision', collapse: 'conversation' },
    ])
  })

  it('rejects with a displayable message and keeps the transport error as cause', async () => {
    apiFake.on(CANVAS_ROUTE, notFound())
    await expect(fetchFlowCanvas('f')).rejects.toMatchObject({
      message: 'Failed to load the flow canvas.',
      cause: { response: { status: 404 } },
    })
  })
})

describe('x-canvas-client-id', () => {
  it('is one opaque id of the allowed shape, the same for every request of this tab', async () => {
    expect(CANVAS_CLIENT_ID).toMatch(/^[A-Za-z0-9_-]{1,64}$/)
    apiFake.on(CANVAS_ROUTE, apiFake.ok(RAW))
    await fetchFlowCanvas('a')
    await fetchFlowCanvas('b')
    await settle()
    expect(apiFake.requests.map((request) => request.headers['x-canvas-client-id'])).toEqual([CANVAS_CLIENT_ID, CANVAS_CLIENT_ID])
  })
})

describe('saveFlowCanvasLayout', () => {
  it('PUTs snake_case positions / viewport and normalizes the result', async () => {
    apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', apiFake.ok({
      ok: true, flow_id: 'f', saved_positions: 1, viewport_saved: false, ignored: [{ node_key: 'tmp_9', reason: 'unknown_node_key' }],
    }))
    const result = await saveFlowCanvasLayout('flowgate.v02.0051', { positions: [{ nodeKey: 'doc:a', x: 320, y: 60 }], viewport: null })
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'PUT', path: '/api/v1/flows/flowgate.v02.0051/canvas/layout' })
    expect(apiFake.requests[0].body).toEqual({
      positions: [{ node_key: 'doc:a', x: 320, y: 60 }], viewport: null,
    })
    expect(apiFake.requests[0].headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(result).toEqual({ savedPositions: 1, viewportSaved: false, ignored: [{ nodeKey: 'tmp_9', reason: 'unknown_node_key' }] })
  })
})

describe('project store Canvas loaders', () => {
  it('loadFlowCanvas / saveFlowCanvasLayout go through the same transport', async () => {
    setActivePinia(createPinia())
    apiFake.on(CANVAS_ROUTE, apiFake.ok(RAW))
    apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', apiFake.ok({ saved_positions: 0, viewport_saved: true, ignored: [] }))
    const store = useProjectStore()
    expect((await store.loadFlowCanvas('flowgate.v02.0048')).flowId).toBe('flowgate.v02.0048')
    expect(await store.saveFlowCanvasLayout('f', { positions: [], viewport: { x: 1, y: 2, zoom: 1 } })).toEqual({
      savedPositions: 0, viewportSaved: true, ignored: [],
    })
  })
})
