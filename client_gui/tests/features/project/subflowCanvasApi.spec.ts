import { describe, expect, it } from 'vitest'
import { fetchFlowCanvas, saveFlowCanvasLayout } from '@/features/project/flowCanvasApi'
import { moveFlowCards, removeFlowSubflow, saveFlowGraphDraft } from '@/features/project/flowGraphApi'
import { startFlowRun } from '@/features/project/flowRunApi'
import { apiFake } from '@testkit/network/apiFake'

const node = (node_key: string, kind: string, more: Record<string, unknown> = {}) => ({
  node_key, identity_source: 'graph', origin: 'graph', kind, doc_type: null, title: 'Payment', state: 'waiting',
  position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false }, document: null, slot: null, ...more,
})
const body = (nodes: unknown[], more: Record<string, unknown> = {}) => ({
  ok: true, flow_id: 'f', project_id: 'p', ownership: { state: 'graph' }, projection: 'graph', nodes, edges: [], ...more,
})

describe('the Canvases of a Flow with subflows', () => {
  it('reads a subflow card with its progress, and names nothing for the main Canvas', async () => {
    apiFake.on('GET /api/v1/flows/f/canvas', apiFake.ok(body([node('gn_s', 'subflow', { cards: 3, done: 1, state: 'running' }), node('gn_a', 'task')])))
    const canvas = await fetchFlowCanvas('f')
    expect(apiFake.requests[0]!.query).not.toHaveProperty('subflow')
    expect(canvas.nodes[0]!.subflow).toEqual({ cards: 3, done: 1, state: 'running' })
    expect(canvas.nodes[1]).not.toHaveProperty('subflow')
    expect(canvas).not.toHaveProperty('subflow')
  })

  it('reads the inside of a subflow by its node key', async () => {
    apiFake.on('GET /api/v1/flows/f/canvas', apiFake.ok(body([node('gn_in', 'subflow_start')], {
      subflow: { node_key: 'gn_s', card_ref: null, title: 'Payment', start_node_key: 'gn_in', end_node_key: 'gn_out', cards: 3, done: 1, state: 'running' },
    })))
    const canvas = await fetchFlowCanvas('f', undefined, undefined, 'gn_s')
    expect(apiFake.requests[0]!.query).toMatchObject({ subflow: 'gn_s' })
    expect(canvas.subflow).toMatchObject({ nodeKey: 'gn_s', title: 'Payment', startNodeKey: 'gn_in', endNodeKey: 'gn_out', cards: 3, done: 1, state: 'running' })
  })

  it('a save names its Canvas: main, a subflow, or nothing when the caller named none', async () => {
    const layout = apiFake.on('PUT /api/v1/flows/f/canvas/layout', apiFake.ok({ saved_positions: 0, viewport_saved: false, ignored: [] }))
    const draft = apiFake.on('PUT /api/v1/flows/f/graph/draft', apiFake.ok({ ok: true, flow_id: 'f', draft_version: 2, key_map: {} }))
    for (const subflowKey of [null, 'gn_s', undefined]) {
      await saveFlowCanvasLayout('f', { positions: [], viewport: null, subflowKey })
      await saveFlowGraphDraft('f', { draftVersion: 1, nodes: [], edges: [], subflowKey })
    }
    const names = (requests: readonly { body: unknown }[]) => requests.map((request) => (request.body as { canvas?: string }).canvas)
    expect(names(layout.requests)).toEqual(['main', 'gn_s', undefined])
    expect(names(draft.requests)).toEqual(['main', 'gn_s', undefined])
  })

  it('moves cards, removes a subflow and runs the inside of one', async () => {
    const edited = { draft_version: 5, joins: ['gn_j'], positions: [{ node_key: 'gn_a', x: 3, y: 4 }], added_edges: [{ edge_id: 'ge_1', source: 'gn_a', target: 'gn_j' }], removed_edge_ids: ['ge_0'] }
    const result = { draftVersion: 5, joins: ['gn_j'], positions: [{ nodeKey: 'gn_a', x: 3, y: 4 }], addedEdges: [{ edgeId: 'ge_1', source: 'gn_a', target: 'gn_j' }], removedEdgeIds: ['ge_0'] }
    const move = apiFake.on('POST /api/v1/flows/f/graph/draft/move', apiFake.ok({ ...edited, moved: ['gn_a'] }))
    const remove = apiFake.on('DELETE /api/v1/flows/f/graph/subflows/gn_s', apiFake.ok({ ...edited, removed_node_keys: ['gn_s'] }))
    const run = apiFake.on('POST /api/v1/flows/f/runs', apiFake.ok({ ok: true, run: { run_id: 'r', status: 'running', subflow: 'gn_s' } }))
    expect(await moveFlowCards('f', 4, ['gn_a'], null)).toMatchObject({ ...result, nodeKeys: ['gn_a'] })
    expect(move.requests[0]!.body).toEqual({ draft_version: 4, cards: ['gn_a'], subflow: null })
    expect(await removeFlowSubflow('f', 4, 'gn_s')).toMatchObject({ ...result, nodeKeys: ['gn_s'] })
    expect(remove.requests[0]!.query).toEqual({ draft_version: '4' })
    expect((await startFlowRun('f', 'step', undefined, 'gn_s')).subflow).toBe('gn_s')
    await startFlowRun('f', 'step')
    expect(run.requests.map((request) => (request.body as { subflow?: string }).subflow)).toEqual(['gn_s', undefined])
  })
})
