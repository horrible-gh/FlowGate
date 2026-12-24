// The arrows inside a subflow. Its cards run from the start card to the end card, so the last card of a way leads to the
// end by itself: placing the first card, connecting, cutting and removing keep that. An arrow to the end that a person cut
// stays cut (`cut`) until that card goes on to another one. Pure: no Vue, no transport.
import { SUBFLOW_END_NODE_TYPE, SUBFLOW_START_NODE_TYPE } from '../graph/subflow'
import type { DraftEdge, DraftModel, DraftNode } from './draftModel'
import type { EditCommand } from './graphEditCommands'

type Link = Pick<DraftEdge, 'source' | 'target'>

/** The start and end card of an inner Canvas. */
export interface InnerFrame {
  readonly start: string
  readonly end: string
}

export interface InnerRules {
  /** The last cards whose arrow to the end a person cut. */
  readonly cut: ReadonlySet<string>
  discarded(key: string): boolean
  newKey(): string
  /** The end card takes no arrow any more (its work is through). */
  readonly closed: boolean
}

/** The frame of an inner Canvas, or null for the main one. */
export function innerFrame(model: DraftModel): InnerFrame | null {
  const key = (nodeType: string) => model.nodes.find((node) => node.nodeType === nodeType)?.key
  const start = key(SUBFLOW_START_NODE_TYPE)
  const end = key(SUBFLOW_END_NODE_TYPE)
  return start && end ? { start, end } : null
}

/**
 * Whether the two cards cannot be connected because of the frame: nothing leads to the start or away from the end, a card
 * that already goes on does not lead to the end as well, and a way starts at a card nothing else leads to.
 */
export function frameRefuses(model: DraftModel, source: string, target: string): boolean {
  const frame = innerFrame(model)
  if (!frame) return false
  if (source === frame.end || target === frame.start) return true
  if (target === frame.end) return model.edges.some((edge) => edge.source === source)
  return source === frame.start && model.edges.some((edge) => edge.target === target)
}

const goesOn = (links: readonly Link[], key: string) => links.some((link) => link.source === key)

function reachable(links: readonly Link[], from: string): Set<string> {
  const seen = new Set([from])
  const stack = [from]
  while (stack.length) {
    const key = stack.pop()!
    for (const link of links) {
      if (link.source !== key || seen.has(link.target)) continue
      seen.add(link.target)
      stack.push(link.target)
    }
  }
  return seen
}

const arrow = (rules: InnerRules, source: string, target: string): EditCommand =>
  ({ type: 'connect', edge: { key: rules.newKey(), isNew: true, source, target } })

/** Arrows to the end for those of `keys` that are now last on a way from the start. */
function leadToEnd(frame: InnerFrame, links: readonly Link[], keys: Iterable<string>, rules: InnerRules): EditCommand[] {
  if (rules.closed) return []
  const onWay = reachable(links, frame.start)
  return [...keys]
    .filter((key) => key !== frame.end && onWay.has(key) && !goesOn(links, key) && !rules.cut.has(key) && !rules.discarded(key))
    .map((key) => arrow(rules, key, frame.end))
}

/** A person's connection inside a subflow: the arrow, and the ones to the end it makes needless or needed. */
export function planInnerConnect(model: DraftModel, source: string, target: string, rules: InnerRules): EditCommand[] {
  const frame = innerFrame(model)
  if (!frame || target === frame.end) return [arrow(rules, source, target)]
  const straight = model.edges.filter((edge) => edge.source === source && edge.target === frame.end)
  const links: Link[] = [...model.edges.filter((edge) => !straight.includes(edge)), { source, target }]
  // Only the cards this arrow puts on the way: one already on it without an arrow to the end was left so by a person.
  const earlier = reachable(model.edges, frame.start)
  const joined = [...reachable(links, target)].filter((key) => !earlier.has(key))
  return [
    ...straight.map((edge): EditCommand => ({ type: 'disconnect', key: edge.key })),
    arrow(rules, source, target),
    ...leadToEnd(frame, links, joined, rules),
  ]
}

/** What goes with the first cards of an empty subflow: they stand between its start and its end when they are one way. */
export function planFirstPlaced(model: DraftModel, placed: readonly DraftNode[], links: readonly Link[], rules: InnerRules): EditCommand[] {
  const frame = innerFrame(model)
  if (!frame || rules.closed || model.nodes.length > 2) return []
  const heads = placed.filter((node) => !links.some((link) => link.target === node.key))
  if (heads.length !== 1) return []
  return [
    ...model.edges.map((edge): EditCommand => ({ type: 'disconnect', key: edge.key })),
    arrow(rules, frame.start, heads[0].key),
    ...placed.filter((node) => !goesOn(links, node.key)).map((node) => arrow(rules, node.key, frame.end)),
  ]
}

/** What goes with a removal inside a subflow: a card before a removed one that is last now leads to the end. */
export function planAfterRemoval(model: DraftModel, edited: DraftModel, rules: InnerRules): EditCommand[] {
  const frame = innerFrame(edited)
  if (!frame) return []
  const kept = new Set(edited.nodes.map((node) => node.key))
  const led = new Set(model.edges.filter((edge) => kept.has(edge.source) && !kept.has(edge.target)).map((edge) => edge.source))
  return leadToEnd(frame, edited.edges, led, rules)
}

/** What goes with a person's cut of an arrow between two cards inside a subflow: the card it leaves last leads to the end. */
export function planAfterCut(model: DraftModel, edgeKey: string, rules: InnerRules): EditCommand[] {
  const frame = innerFrame(model)
  const edge = model.edges.find((candidate) => candidate.key === edgeKey)
  if (!frame || !edge || edge.source === frame.start || edge.target === frame.end) return []
  return leadToEnd(frame, model.edges.filter((other) => other !== edge), [edge.source], rules)
}

/** The card whose arrow to the end a person cuts here, or null (any other arrow). */
export function cutBy(model: DraftModel, edgeKey: string): string | null {
  const edge = model.edges.find((candidate) => candidate.key === edgeKey)
  return edge && edge.target === innerFrame(model)?.end ? edge.source : null
}
