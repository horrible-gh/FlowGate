// Canvas Graph routes that can lose a write: a lost write is stored only when its commit is called.
import { createPinia, setActivePinia } from 'pinia'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { waitUntil } from '@testkit/time/waitUntil'
import { useProjectStore } from '@/features/project'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { changedFlowOf } from '@/features/project/flowCanvasEvents'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { LAYOUT_SAVE_DELAY_MS } from '@/features/designer/center/layoutSaveQueue'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec, readPaletteDragData, writePaletteDragData } from '@/features/palette/paletteCatalog'

export const LOST_WRITE_FLOW = 'p.canvas.lost'

export interface LostWriteCard {
  key: string
  title: string
  docType: string | null
  palette: string | null
  x: number
  y: number
}

export interface LostWriteFlow {
  draftVersion: number
  cards: LostWriteCard[]
  edges: Array<{ id: string; source: string; target: string }>
}

/** 'answer': the write is stored and answered now. 'lost': the answer is lost, the write is stored only on commit(). */
export type LostWriteMode = 'answer' | 'lost'

export type CommitEvent = Record<string, unknown>

export interface LostWriteServer {
  flows: Record<string, LostWriteFlow>
  draftModes: LostWriteMode[]
  layoutModes: LostWriteMode[]
  /** The change events of the writes that were answered, as the server publishes them. */
  events: CommitEvent[]
  /** Stores the oldest lost write and returns its own change event. */
  commit: () => CommitEvent
  pendingCount: () => number
}

const flowIdOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')

/** Registers the Canvas routes of the Flow server; the test pushes the answer mode of the next writes. */
export function createLostWriteServer(): LostWriteServer {
  const flows: Record<string, LostWriteFlow> = {}
  const pending: Array<() => CommitEvent> = []
  const draftModes: LostWriteMode[] = []
  const layoutModes: LostWriteMode[] = []
  const events: CommitEvent[] = []
  let keyNo = 0
  // The server resolves a modern 128-bit client key deterministically so a lost response can be recovered without duplicates.
  const resolveKey = (prefix: 'gn_' | 'ge_', key: string) => /^tmp_[0-9a-f]{32}$/.test(key) ? prefix + key.slice(4) : prefix + (++keyNo)

  const canvasOf = (flowId: string) => {
    const flow = flows[flowId]!
    return {
      ok: true, flow_id: flowId, project_id: 'p',
      ownership: { state: 'unassigned', sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
      projection: 'documents', view: null,
      graph: {
        draft: flow.draftVersion > 0
          ? { draft_version: flow.draftVersion, base_revision_no: null, updated_at: 't', updated_by: 'u', confirmable: true, blocked_reason: null }
          : null,
        latest_revision_no: null, root_binding: null,
      },
      nodes: flow.cards.map((card) => ({
        node_key: card.key, identity_source: 'graph_node', origin: 'draft_node', kind: card.docType === 'R' ? 'requirement' : 'task',
        doc_type: card.docType, title: card.title, state: 'draft', position: { x: card.x, y: card.y, source: 'saved' },
        editable: { move: true, structure: true }, document: null, slot: null, node_run: null,
        graph_node: { node_type: 'document', label: card.title, palette_item_id: card.palette, assignee: null, root_bound: false },
      })),
      edges: flow.edges.map((e) => ({ edge_id: e.id, edge_class: 'execution', origin: 'graph', source: e.source, target: e.target, relation: null, condition: null, editable: true })),
      external_relations: [], viewport: null, run: null,
      identity: { sequence_tag: null, rematched: false, retired_node_keys: [] },
      collapsed: { applied: ['conversation'], ignored_keys: [], hidden_counts: {} },
    }
  }

  /** Stores a draft save: new cards and edges take server keys, and the draft version goes up. */
  const storeDraft = (flowId: string, body: Record<string, any>, keyMap: Record<string, string>): number => {
    const flow = flows[flowId]!
    flow.cards = body.nodes.map((n: Record<string, any>, i: number) => {
      const kept = n.node_key ? flow.cards.find((c) => c.key === n.node_key) : undefined
      const key = n.node_key ?? (keyMap[n.client_key] = resolveKey('gn_', n.client_key))
      return { key, title: n.label, docType: n.doc_type, palette: n.palette_item_id, x: kept?.x ?? 260 * i, y: kept?.y ?? 0 }
    })
    flow.edges = body.edges.map((e: Record<string, any>) => ({ id: e.edge_id ?? (keyMap[e.client_key] = resolveKey('ge_', e.client_key)), source: keyMap[e.source] ?? e.source, target: keyMap[e.target] ?? e.target }))
    flow.draftVersion += 1
    return flow.draftVersion
  }

  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => apiFake.ok(canvasOf(flowIdOf(request))))

  apiFake.on('PUT /api/v1/flows/:flow/graph/draft', (request) => {
    const flowId = flowIdOf(request)
    const body = request.body as Record<string, any>
    if (flows[flowId]!.draftVersion !== body.draft_version) {
      return httpError(409, { error: { code: 'draft_version_conflict' } })
    }
    const keyMap: Record<string, string> = {}
    if ((draftModes.shift() ?? 'answer') === 'lost') {
      pending.push(() => ({ flow_id: flowId, reason: 'draft', draft_version: storeDraft(flowId, body, keyMap), node_keys: [], origin_client_id: CANVAS_CLIENT_ID }))
      return networkError()
    }
    const version = storeDraft(flowId, body, keyMap)
    events.push({ flow_id: flowId, reason: 'draft', draft_version: version, node_keys: [], origin_client_id: CANVAS_CLIENT_ID })
    return apiFake.ok({ flow_id: flowId, draft_version: version, key_map: keyMap, removed_node_keys: [], removed_edge_ids: [] })
  })

  apiFake.on('PUT /api/v1/flows/:flow/canvas/layout', (request) => {
    const flowId = flowIdOf(request)
    const body = request.body as Record<string, any>
    const storeLayout = (): string[] => {
      const keys: string[] = []
      for (const p of body.positions) {
        const card = flows[flowId]!.cards.find((c) => c.key === p.node_key)
        if (card) {
          Object.assign(card, { x: p.x, y: p.y })
          keys.push(card.key)
        }
      }
      return keys
    }
    if ((layoutModes.shift() ?? 'answer') === 'lost') {
      pending.push(() => ({ flow_id: flowId, reason: 'layout', draft_version: null, node_keys: storeLayout(), origin_client_id: CANVAS_CLIENT_ID }))
      return networkError()
    }
    const keys = storeLayout()
    events.push({ flow_id: flowId, reason: 'layout', draft_version: null, node_keys: keys, origin_client_id: CANVAS_CLIENT_ID })
    return apiFake.ok({ flow_id: flowId, saved_positions: keys.length, viewport_saved: false, ignored: [] })
  })

  return {
    flows,
    draftModes,
    layoutModes,
    events,
    commit: () => pending.shift()!(),
    pendingCount: () => pending.length,
  }
}

/** Opens LOST_WRITE_FLOW on a session that reads the Flow through the server's routes; `deliver` sends one change event. */
export async function openLostWriteFlow(
  server: LostWriteServer,
  flow: LostWriteFlow,
): Promise<{ center: DesignerCenterSession; deliver: (payload: CommitEvent) => string | null }> {
  server.flows[LOST_WRITE_FLOW] = flow
  setActivePinia(createPinia())
  const store = useProjectStore()
  const serverSource = createServerFlowGraphSource({
    loadFlowCanvas: store.loadFlowCanvas,
    saveFlowCanvasLayout: store.saveFlowCanvasLayout,
    saveFlowGraphDraft: store.saveFlowGraphDraft,
    validateFlowGraphDraft: store.validateFlowGraphDraft,
    confirmFlowGraphRevision: store.confirmFlowGraphRevision,
  })
  let handlers: Parameters<NonNullable<FlowGraphSource['watchChanges']>>[1] | null = null
  const source: FlowGraphSource = {
    ...serverSource,
    watchChanges: (_projectId, next) => {
      handlers = next
      return () => {
        handlers = null
      }
    },
  }
  const center = createDesignerCenterSession({
    source,
    layoutSaveDelayMs: LAYOUT_SAVE_DELAY_MS,
    draftSaveDelayMs: 0,
    readDrop: (transfer) => {
      const definition = readPaletteDragData(transfer)
      return definition ? paletteNodeSpec(definition) : null
    },
  })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: LOST_WRITE_FLOW, flowName: LOST_WRITE_FLOW })
  await waitUntil(() => center.state.graphs[LOST_WRITE_FLOW]?.status === 'ready')
  const deliver = (payload: CommitEvent): string | null => {
    const flowId = changedFlowOf(JSON.stringify({ type: 'graph_canvas_changed', group_id: payload.flow_id, payload }))
    if (flowId) handlers?.changed(flowId)
    return flowId
  }
  return { center, deliver }
}

/** A palette card dragged onto the Canvas, as the Designer's palette writes it. */
export function dataTransfer(itemId: string, label: string): DataTransfer {
  const store = new Map<string, string>()
  const transfer = { setData: (k: string, v: string) => store.set(k, v), getData: (k: string) => store.get(k) ?? '', effectAllowed: 'none' }
  const item = DEFAULT_PALETTE_ITEMS.find((i) => i.id === itemId)!
  writePaletteDragData(transfer as unknown as DataTransfer, paletteItemDefinition(item, label))
  return transfer as unknown as DataTransfer
}

/** The cards and edges the Canvas shows now. */
export function screenOf(center: DesignerCenterSession) {
  const load = center.state.graphs[LOST_WRITE_FLOW]
  if (load?.status !== 'ready') throw new Error(`not ready: ${load?.status}`)
  const graph = load.graph as FlowGraph
  return {
    cards: graph.nodes.map((n) => ({ id: n.id, title: n.title, x: n.x, y: n.y })).sort((a, b) => a.id.localeCompare(b.id)),
    edges: graph.edges.map((e) => [e.source, e.target]),
  }
}

/** The cards and edges the server stores. */
export function storedOf(server: LostWriteServer) {
  const flow = server.flows[LOST_WRITE_FLOW]!
  return {
    cards: flow.cards.map((c) => ({ id: c.key, title: c.title, x: c.x, y: c.y })).sort((a, b) => a.id.localeCompare(b.id)),
    edges: flow.edges.map((e) => [e.source, e.target]),
  }
}
