// The outline of a whole Flow: every card and arrow of its main Canvas and of the inside of each subflow. The Graph read
// brings it beside the shown Canvas, so what depends on the other Canvases (may a card go into a subflow, what goes with
// a removed one, is there anything to run inside) is judged without a request. The server judges again; it owns the rules.
// Pure: no Vue, no transport.
import type { FlowGraph, FlowGraphNode } from './flowGraph'
import type { FlowRunInfo } from './flowGraphSource'
import { SUBFLOW_END_NODE_TYPE, SUBFLOW_NODE_TYPE, SUBFLOW_START_NODE_TYPE, subflowReach } from './subflow'

export interface OutlineCard {
  readonly key: string
  readonly nodeType: string
  readonly docType: string | null
  /** The subflow the card is inside of; null on the main Canvas. */
  readonly subflowKey: string | null
}

export interface FlowOutline {
  readonly cards: readonly OutlineCard[]
  readonly links: ReadonlyArray<{ readonly source: string; readonly target: string }>
}

/** Card states of work that is through or under way; a started card also counts the returned one (server `editing`). */
const PROGRESSED: readonly string[] = ['done', 'open', 'review']
const STARTED: readonly string[] = [...PROGRESSED, 'rejected']
const WORKING: readonly string[] = ['open', 'review']
const ROOT_DOC_TYPES: readonly string[] = ['R', 'B']
const FRAME_TYPES: readonly string[] = [SUBFLOW_START_NODE_TYPE, SUBFLOW_END_NODE_TYPE]

/** A Flow as its outline, its shown Graph (newer than the outline) and its run tell it. */
export interface FlowFacts {
  readonly graph: FlowGraph
  readonly cards: ReadonlyMap<string, OutlineCard>
  readonly links: FlowOutline['links']
  status(key: string): string | null
  discarded(key: string): boolean
}

export function flowFacts(graph: FlowGraph, run?: Pick<FlowRunInfo, 'nodeRuns'> | null): FlowFacts {
  const shown = graph.subflow?.nodeKey ?? null
  const cards = new Map<string, OutlineCard>()
  for (const card of graph.outline?.cards ?? []) if (card.subflowKey !== shown) cards.set(card.key, card)
  for (const node of graph.nodes) {
    if (node.definition) cards.set(node.id, { key: node.id, nodeType: node.definition.nodeType, docType: node.definition.docType, subflowKey: shown })
  }
  const elsewhere = (key: string) => cards.has(key) && cards.get(key)!.subflowKey !== shown
  const links = [
    ...(graph.outline?.links ?? []).filter((link) => elsewhere(link.source) && elsewhere(link.target)),
    ...graph.edges.filter((edge) => edge.edgeClass !== 'reference').map(({ source, target }) => ({ source, target })),
  ]
  const statuses = new Map<string, string>()
  const discards = new Map<string, boolean>(Object.entries(graph.discards ?? {}))
  for (const node of graph.nodes) if (node.nodeRun?.status) statuses.set(node.id, node.nodeRun.status)
  for (const nodeRun of run?.nodeRuns ?? []) {
    statuses.set(nodeRun.nodeKey, nodeRun.status)
    if (typeof nodeRun.discarded === 'boolean') discards.set(nodeRun.nodeKey, nodeRun.discarded)
  }
  return { graph, cards, links, status: (key) => statuses.get(key) ?? null, discarded: (key) => discards.get(key) === true }
}

const before = (facts: FlowFacts, key: string) => facts.links.filter((link) => link.target === key).map((link) => link.source)
const after = (facts: FlowFacts, key: string) => facts.links.filter((link) => link.source === key).map((link) => link.target)

function reach(from: string, next: (key: string) => readonly string[]): Set<string> {
  const seen = new Set<string>()
  const stack = [from]
  while (stack.length) {
    for (const key of next(stack.pop()!)) {
      if (seen.has(key)) continue
      seen.add(key)
      stack.push(key)
    }
  }
  return seen
}

/** Every card inside the subflow, its start and end included. */
const membersOf = (facts: FlowFacts, subflowKey: string) => [...facts.cards.values()].filter((card) => card.subflowKey === subflowKey)

/** The cards a person put inside the subflow. */
export const innerCards = (facts: FlowFacts, subflowKey: string): OutlineCard[] =>
  membersOf(facts, subflowKey).filter((card) => !FRAME_TYPES.includes(card.nodeType))

/** How many cards go with the subflow when it is removed; the count the Canvas shows when the outline was not read. */
export function innerCardCount(facts: FlowFacts, subflowKey: string): number {
  if (facts.graph.outline) return innerCards(facts, subflowKey).length
  return facts.graph.nodes.find((node) => node.id === subflowKey)?.subflow?.cards ?? 0
}

function isIn(facts: FlowFacts, key: string, states: readonly string[]): boolean {
  const own = (card: string) => !facts.discarded(card) && states.includes(facts.status(card) ?? '')
  if (facts.cards.get(key)?.nodeType !== SUBFLOW_NODE_TYPE) return own(key)
  return membersOf(facts, key).some((card) => card.nodeType !== SUBFLOW_START_NODE_TYPE && own(card.key))
}

const running = (facts: FlowFacts, subflowKey: string): boolean => {
  const state = facts.graph.nodes.find((node) => node.id === subflowKey)?.subflow?.state
    ?? (facts.graph.subflow?.nodeKey === subflowKey ? facts.graph.subflow.state : undefined)
  return state === 'running' || state === 'merging' || isIn(facts, subflowKey, WORKING)
}

/** A card that never changes its Canvas: a requirement or bug card, a subflow, its start and its end. */
function isFixed(node: FlowGraphNode): boolean {
  const { nodeType, docType, rootBound } = node.definition!
  return rootBound || node.kind === 'requirement' || ROOT_DOC_TYPES.includes(docType ?? '') || nodeType === SUBFLOW_NODE_TYPE
    || FRAME_TYPES.includes(nodeType)
}

/** Of the cards asked to come out of the open subflow, those that do: its start and its end always stay inside. */
export const cardsComingOut = (facts: FlowFacts, keys: readonly string[]): string[] =>
  keys.filter((key) => !FRAME_TYPES.includes(facts.cards.get(key)?.nodeType ?? ''))

/** The shown cards may leave their Canvas, and the subflow (in or out of which they go) may change now. */
function mayMove(facts: FlowFacts, keys: readonly string[], subflowKey: string): boolean {
  const free = (key: string) => {
    const node = facts.graph.nodes.find((candidate) => candidate.id === key)
    return !!node?.definition && node.structureEditable === true && !isFixed(node) && !isIn(facts, key, STARTED)
  }
  return keys.length > 0 && keys.every(free) && !running(facts, subflowKey)
    && !after(facts, subflowKey).some((key) => isIn(facts, key, STARTED))
}

/** Whether the shown cards may go to that Canvas now: into a subflow from the main one, or (null) out of the open one. */
export function canMoveCards(facts: FlowFacts, keys: readonly string[], to: string | null): boolean {
  const inside = facts.graph.subflow?.nodeKey ?? null
  if (to === null) return inside !== null && mayMove(facts, cardsComingOut(facts, keys), inside)
  return inside === null && facts.cards.get(to)?.nodeType === SUBFLOW_NODE_TYPE && mayMove(facts, keys, to)
}

/** Whether the subflow may be removed now: nothing inside has progressed, and nothing right after it either. */
export function canRemoveSubflow(facts: FlowFacts, subflowKey: string): boolean {
  if (facts.cards.get(subflowKey)?.nodeType !== SUBFLOW_NODE_TYPE) return false
  const state = facts.graph.nodes.find((node) => node.id === subflowKey)?.subflow?.state
  return subflowReach(state) === 'waiting' && !running(facts, subflowKey) && !isIn(facts, subflowKey, PROGRESSED)
    && !after(facts, subflowKey).some((key) => isIn(facts, key, PROGRESSED))
}

/** The work of a main card is through: nothing after it waits for it. */
function isThrough(facts: FlowFacts, key: string): boolean {
  const card = facts.cards.get(key)
  if (!card || facts.discarded(key) || ROOT_DOC_TYPES.includes(card.docType ?? '')) return true
  if (card.nodeType !== SUBFLOW_NODE_TYPE) return facts.status(key) === 'done'
  return membersOf(facts, key).some((member) => member.nodeType === SUBFLOW_END_NODE_TYPE && facts.status(member.key) === 'done')
}

/**
 * Whether the inside of a subflow can be run on its own now: it comes after the requirement, every main card before it is
 * through, and a card inside is next. Only the cards on a way from the start to the end run, as the server takes them; the
 * end card is one to run once the cards before it are through (it merges them).
 */
export function canRunSubflow(facts: FlowFacts, subflowKey: string): boolean {
  if (!facts.graph.outline) return true
  const earlier = [...reach(subflowKey, (key) => before(facts, key))]
  const isRoot = (key: string) => ROOT_DOC_TYPES.includes(facts.cards.get(key)?.docType ?? '')
  if (!earlier.some(isRoot) || !earlier.every((key) => isThrough(facts, key))) return false
  const frame = (nodeType: string) => membersOf(facts, subflowKey).find((card) => card.nodeType === nodeType)?.key
  const start = frame(SUBFLOW_START_NODE_TYPE)
  const end = frame(SUBFLOW_END_NODE_TYPE)
  if (!start || !end) return false
  const leading = reach(end, (key) => before(facts, key)).add(end)
  const onWay = new Set([...reach(start, (key) => after(facts, key))].filter((key) => leading.has(key)))
  const through = (key: string) => key === start || facts.discarded(key) || facts.status(key) === 'done'
  return [...onWay].some((key) => {
    if (through(key)) return false
    const previous = before(facts, key).filter((from) => from === start || onWay.has(from))
    if (key === end && !previous.some((from) => from !== start)) return false
    return previous.every(through)
  })
}
