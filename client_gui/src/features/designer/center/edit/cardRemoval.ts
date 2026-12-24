// Deleting a discarded card joins the card before it to the card after it (A -> [B] -> C becomes A -> C), so the work
// after it keeps its place. A card that is not discarded is deleted with its arrows, as before.
// Several cards before it and several after it: which one goes on to which is the person's to say, so the card stays
// until its arrows are tidied. Pure: no Vue, no transport.
import type { FlowGraph } from '../graph/flowGraph'
import type { DraftEdge, DraftModel } from './draftModel'
import type { EditCommand } from './graphEditCommands'

type Link = Pick<DraftEdge, 'source' | 'target'>

const cardsBefore = (links: readonly Link[], key: string) =>
  [...new Set(links.filter((link) => link.target === key && link.source !== key).map((link) => link.source))]
const cardsAfter = (links: readonly Link[], key: string) =>
  [...new Set(links.filter((link) => link.source === key && link.target !== key).map((link) => link.target))]

/** The arrows of a shown Graph a delete goes by (a reference line is no arrow). */
export const shownLinks = (graph: FlowGraph | null): readonly Link[] => graph?.edges.filter((edge) => edge.edgeClass !== 'reference') ?? []

/** Several cards on both sides of `key`: its delete cannot tell how to join them. */
export function joinAmbiguous(links: readonly Link[], key: string): boolean {
  return cardsBefore(links, key).length > 1 && cardsAfter(links, key).length > 1
}

/** `to` still comes after `from`, by a path whose cards between them are not discarded (a discarded one is never waited for). */
function follows(links: readonly Link[], from: string, to: string, discarded: (key: string) => boolean): boolean {
  const seen = new Set<string>([from])
  const stack = [from]
  while (stack.length) {
    for (const next of cardsAfter(links, stack.pop()!)) {
      if (next === to) return true
      if (seen.has(next) || discarded(next)) continue
      seen.add(next)
      stack.push(next)
    }
  }
  return false
}

export interface CardRemoval {
  /** The cards out, then the joining arrows: one edit. */
  readonly commands: readonly EditCommand[]
  readonly removed: readonly string[]
}

/** The edit that deletes `keys` from the draft; a discarded card that cannot be joined over is left out of `removed`. */
export function planCardRemoval(
  model: DraftModel, keys: readonly string[], discarded: (key: string) => boolean, newKey: () => string,
): CardRemoval {
  const known = new Set(model.nodes.map((node) => node.key))
  const asked = [...new Set(keys)].filter((key) => known.has(key))
  // Cards that take their arrows along go first: they may leave a discarded card with one neighbour on a side.
  let waiting = [...asked.filter((key) => !discarded(key)), ...asked.filter(discarded)]
  const removed: string[] = []
  let links: readonly Link[] = model.edges
  for (let progress = true; progress;) {
    progress = false
    const kept: string[] = []
    for (const key of waiting) {
      const joins = discarded(key)
      if (joins && joinAmbiguous(links, key)) {
        kept.push(key)
        continue
      }
      const before = joins ? cardsBefore(links, key) : []
      const after = joins ? cardsAfter(links, key) : []
      links = links.filter((link) => link.source !== key && link.target !== key)
      for (const source of before) {
        for (const target of after) {
          if (source !== target && !follows(links, source, target, discarded)) links = [...links, { source, target }]
        }
      }
      removed.push(key)
      progress = true
    }
    waiting = kept
  }
  const drawn: ReadonlySet<Link> = new Set(model.edges)
  return {
    removed,
    commands: [
      ...removed.map((key): EditCommand => ({ type: 'remove_node', key })),
      ...links.filter((link) => !drawn.has(link)).map((link): EditCommand => ({ type: 'connect', edge: { key: newKey(), isNew: true, ...link } })),
    ],
  }
}
