// A small server of one Flow whose definition the edits of two Canvases change: R -> A -> S -> Z on the main Canvas and
// start -> B -> C -> end inside S. It keeps the draft version, the stored keys and the places, and refuses what the real one
// refuses (an old version, an unknown stored key, a whole save that leaves an inner card out).
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'

interface Card { key: string; nodeType: string; docType: string | null; label: string; subflowKey: string | null; x: number; y: number }
interface Arrow { key: string; source: string; target: string }

const card = (key: string, nodeType: string, x: number, subflowKey: string | null = null, docType: string | null = 'T'): Card =>
  ({ key, nodeType, docType, label: key, subflowKey, x, y: 0 })

const refuse = (status: number, code: string) => Object.assign(new Error(code), { status, code })

export function subflowEditServer(options: { empty?: boolean } = {}) {
  let made = 0
  const inner = options.empty ? [] : [card('gn_b', 'document', 200, 'gn_s'), card('gn_c', 'document', 400, 'gn_s')]
  const way = ['gn_in', ...inner.map(({ key }) => key), 'gn_out']
  const server = {
    version: 3,
    cards: [
      card('gn_r', 'document', 0, null, 'R'), card('gn_a', 'document', 200), card('gn_s', 'subflow', 400, null, null), card('gn_z', 'document', 600),
      card('gn_in', 'subflow_start', 0, 'gn_s', null), ...inner, card('gn_out', 'subflow_end', 600, 'gn_s', null),
    ],
    arrows: [
      { key: 'ge_ra', source: 'gn_r', target: 'gn_a' }, { key: 'ge_as', source: 'gn_a', target: 'gn_s' }, { key: 'ge_sz', source: 'gn_s', target: 'gn_z' },
      ...way.slice(1).map((target, i) => ({ key: `ge_in${i}`, source: way[i]!, target })),
    ] as Arrow[],
    run: { runId: 'run_1', status: 'idle', openNodeKeys: [], pendingPropagationCount: 0, pendingNodeKeys: [], nodeRuns: [] } as unknown as FlowRunInfo,
    calls: [] as unknown[][],
    /** The next move is refused with this code. */
    refuseMove: null as string | null,
  }
  const at = (key: string) => server.cards.find((one) => one.key === key)
  const names = (key: string) => at(key)?.label ?? key
  const link = (source: string, target: string) => { server.arrows.push({ key: `ge_n${(made += 1)}`, source, target }) }
  const requireVersion = (version: number) => { if (version !== server.version) throw refuse(409, 'draft_version_conflict') }
  const takeOff = (key: string) => {
    const into = server.arrows.filter((arrow) => arrow.target === key)
    const out = server.arrows.filter((arrow) => arrow.source === key)
    server.arrows = server.arrows.filter((arrow) => !into.includes(arrow) && !out.includes(arrow))
    for (const before of into) for (const after of out) link(before.source, after.target)
  }
  const placeAfter = (key: string, source: string) => {
    const next = server.arrows.filter((arrow) => arrow.source === source)
    server.arrows = server.arrows.filter((arrow) => !next.includes(arrow))
    link(source, key)
    for (const arrow of next) link(key, arrow.target)
  }

  function store(content: FlowDraftContent, canvas: string | null | undefined) {
    const keyMap: Record<string, string> = {}
    const name = (key: string) => keyMap[key] ?? key
    for (const node of content.nodes) {
      if (node.isNew) keyMap[node.key] = `gn_n${(made += 1)}`
      else if (!at(node.key)) throw refuse(422, 'unknown_node')
    }
    if (canvas === undefined) {
      const sent = new Set(content.nodes.map(({ key }) => key))
      if (server.cards.some((one) => one.subflowKey !== null && !sent.has(one.key))) throw refuse(422, 'subflow_canvas_required')
    }
    const here = (one: Card) => canvas === undefined || one.subflowKey === canvas
    const stays = new Set(server.cards.filter((one) => !here(one)).map(({ key }) => key))
    const edited = content.nodes.map((node): Card => at(node.key) ?? {
      key: name(node.key), nodeType: node.nodeType, docType: node.docType, label: node.label, x: 900, y: 900,
      subflowKey: canvas === undefined ? (node.subflowKey ? name(node.subflowKey) : null) : canvas,
    })
    const arrows = content.edges.map((edge) => {
      if (edge.isNew) keyMap[edge.key] = `ge_n${(made += 1)}`
      else if (!server.arrows.some(({ key }) => key === edge.key)) throw refuse(422, 'unknown_edge')
      return { key: name(edge.key), source: name(edge.source), target: name(edge.target) }
    })
    server.arrows = [...server.arrows.filter((arrow) => stays.has(arrow.source)), ...arrows]
    server.cards = [...server.cards.filter((one) => stays.has(one.key)), ...edited]
    server.version += 1
    return { version: server.version, keyMap }
  }

  const loadGraph = async (_p: string, flowId: string, _view?: string, subflow?: string): Promise<FlowGraph> => {
    if (subflow && !at(subflow)) throw refuse(404, 'subflow_not_found')
    const canvas = subflow ?? null
    const inside = new Set(server.cards.filter((one) => one.subflowKey === canvas).map(({ key }) => key))
    return {
      flowId, ownership: 'graph', viewMode: 'draft', latestRevisionNo: null, run: null,
      nodes: server.cards.filter((one) => inside.has(one.key)).map((one) => ({
        id: one.key, kind: one.nodeType === 'document' ? 'task' : one.nodeType, title: one.label, state: 'waiting', docType: one.docType,
        x: one.x, y: one.y, positionSource: 'saved', movable: true, structureEditable: true, document: null, slot: null, nodeRun: null,
        definition: { nodeType: one.nodeType, docType: one.docType, paletteItemId: null, label: one.label, assignee: null, rootBound: false },
      })),
      edges: server.arrows.filter((arrow) => inside.has(arrow.source)).map(({ key, source, target }) => ({ id: key, source, target, edgeClass: 'execution', editable: true })),
      draft: { version: server.version, editable: true, confirmable: false, blockedReason: null, baseRevisionNo: null },
      outline: {
        cards: server.cards.map(({ key, nodeType, docType, subflowKey }) => ({ key, nodeType, docType, subflowKey })),
        links: server.arrows.map(({ source, target }) => ({ source, target })),
      },
      ...(subflow ? { subflow: { nodeKey: subflow, cardRef: null, title: names(subflow), startNodeKey: null, endNodeKey: null, cards: 0, done: 0, state: 'waiting' } } : {}),
    }
  }

  const source: FlowGraphSource = {
    isSample: false,
    loadGraph,
    saveLayout: async (_p, _f, change) => {
      const known = change.positions.filter(({ nodeId }) => at(nodeId))
      for (const place of known) Object.assign(at(place.nodeId)!, { x: place.x, y: place.y })
      return { ignoredNodeIds: change.positions.filter((place) => !known.includes(place)).map(({ nodeId }) => nodeId) }
    },
    saveDraft: async (_p, _f, version, content, subflow) => {
      requireVersion(version)
      return store(content, subflow ?? null)
    },
    saveWhole: async (_p, _f, version, content) => {
      requireVersion(version)
      return store(content, undefined)
    },
    loadWhole: async () => ({
      version: server.version,
      nodes: server.cards.map(({ key, nodeType, docType, label, subflowKey }) => ({ key, nodeType, docType, paletteItemId: null, label, assignee: null, subflowKey })),
      edges: server.arrows.map((arrow) => ({ ...arrow })),
    }),
    moveCards: async (_p, _f, version, keys, subflow) => {
      server.calls.push(['move', [...keys], subflow])
      requireVersion(version)
      if (server.refuseMove) throw refuse(409, server.refuseMove)
      for (const key of keys) {
        const from = at(key)!.subflowKey
        takeOff(key)
        const last = subflow === null ? from! : server.arrows.find((arrow) => at(arrow.target)?.nodeType === 'subflow_end')!.source
        Object.assign(at(key)!, { subflowKey: subflow, x: 1000, y: 500 })
        placeAfter(key, last)
      }
      server.version += 1
    },
    removeSubflow: async (_p, _f, version, key) => {
      server.calls.push(['remove', key])
      requireVersion(version)
      takeOff(key)
      const gone = new Set([key, ...server.cards.filter((one) => one.subflowKey === key).map((one) => one.key)])
      server.cards = server.cards.filter((one) => !gone.has(one.key))
      server.arrows = server.arrows.filter((arrow) => !gone.has(arrow.source) && !gone.has(arrow.target))
      server.version += 1
    },
    saveNodeTitle: async (_p, _f, key, title) => {
      at(key)!.label = title
      return { title, version: 1 } as never
    },
    loadRun: async () => server.run,
    startRun: async (_p, _f, mode, _request, subflow) => {
      server.calls.push(['run', mode, subflow ?? null])
      return server.run
    },
    stopRun: async () => server.run,
    resumeRun: async () => server.run,
  }

  /** The arrows by card name, and where every card is (Canvas and place). */
  const drawn = () => ({
    arrows: server.arrows.map((arrow) => `${names(arrow.source)}>${names(arrow.target)}`).sort(),
    places: server.cards.map((one) => `${one.label}@${one.subflowKey ? names(one.subflowKey) : 'main'}:${one.x},${one.y}`).sort(),
  })
  const status = (states: Record<string, string>) => {
    server.run = { ...server.run, nodeRuns: Object.entries(states).map(([nodeKey, state]) => ({ nodeKey, status: state })) } as unknown as FlowRunInfo
  }
  return { server, source, drawn, status }
}
