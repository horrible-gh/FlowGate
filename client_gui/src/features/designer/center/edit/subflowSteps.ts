// Edits of two Canvases at once (cards into or out of a subflow, a subflow removed) in a Flow's undo / redo. The server
// makes them, so an entry holds no draft commands: `did` is the edit to make again, `before` / `after` the whole
// definition around it with the places of the cards it took. Taking it back puts what it changed back onto the
// definition as it is then, so what was changed elsewhere meanwhile stays. Pure: no Vue, no transport.
import type { FlowDraftContent, FlowWholeDefinition } from '../graph/flowGraphSource'
import type { NodePlacement } from './editHistory'

type KeyMap = Readonly<Record<string, string>>

export type SubflowEdit =
  /** The cards go into the subflow `to`, or (null) out of the subflow `from`. */
  | { readonly type: 'move'; readonly cards: readonly string[]; readonly from: string | null; readonly to: string | null }
  | { readonly type: 'remove'; readonly subflow: string }

/** Where cards stood on one Canvas (`subflow` null: the main one). */
export interface CanvasPlaces {
  readonly subflow: string | null
  readonly places: readonly NodePlacement[]
}

export interface SubflowUndo {
  readonly before: FlowWholeDefinition
  readonly after: FlowWholeDefinition
  readonly places: readonly CanvasPlaces[]
}

/** `undo` present: an entry to take back; absent: one to make again. */
export interface SubflowStep {
  readonly kind: 'subflow'
  readonly did: SubflowEdit
  readonly undo?: SubflowUndo
}

const to = (keyMap: KeyMap) => (key: string) => keyMap[key] ?? key

const renameDefinition = (whole: FlowWholeDefinition, name: (key: string) => string): FlowWholeDefinition => ({
  version: whole.version,
  nodes: whole.nodes.map((node) => ({ ...node, key: name(node.key), subflowKey: node.subflowKey === null ? null : name(node.subflowKey) })),
  edges: whole.edges.map((edge) => ({ key: name(edge.key), source: name(edge.source), target: name(edge.target) })),
})

/** The entry with some keys renamed (cards and arrows that came back under new ones). */
export function renameSubflowStep(step: SubflowStep, keyMap: KeyMap): SubflowStep {
  const name = to(keyMap)
  const orNull = (key: string | null) => (key === null ? null : name(key))
  const did: SubflowEdit = step.did.type === 'remove'
    ? { type: 'remove', subflow: name(step.did.subflow) }
    : { type: 'move', cards: step.did.cards.map(name), from: orNull(step.did.from), to: orNull(step.did.to) }
  if (!step.undo) return { kind: 'subflow', did }
  return {
    kind: 'subflow',
    did,
    undo: {
      before: renameDefinition(step.undo.before, name),
      after: renameDefinition(step.undo.after, name),
      places: step.undo.places.map(({ subflow, places }) => ({
        subflow: orNull(subflow), places: places.map((place) => ({ ...place, nodeId: name(place.nodeId) })),
      })),
    },
  }
}

/** The definition to go back to from `now`: what the edit changed is undone, everything else is as `now` has it. */
export function definitionBefore({ before, after }: Pick<SubflowUndo, 'before' | 'after'>, now: FlowWholeDefinition): FlowWholeDefinition {
  const keys = (items: ReadonlyArray<{ readonly key: string }>) => new Set(items.map((item) => item.key))
  const [had, made, has] = [before, after, now].map((whole) => ({ nodes: keys(whole.nodes), edges: keys(whole.edges) }))
  const canvas = new Map(before.nodes.map((node) => [node.key, node.subflowKey] as const))
  const nodes = [
    ...now.nodes.filter((node) => had.nodes.has(node.key) || !made.nodes.has(node.key))
      .map((node) => (canvas.has(node.key) ? { ...node, subflowKey: canvas.get(node.key)! } : node)),
    ...before.nodes.filter((node) => !has.nodes.has(node.key) && !made.nodes.has(node.key)),
  ]
  const kept = keys(nodes)
  const edges = [
    ...now.edges.filter((edge) => had.edges.has(edge.key) || !made.edges.has(edge.key)),
    ...before.edges.filter((edge) => !has.edges.has(edge.key) && !made.edges.has(edge.key)),
  ].filter((edge) => kept.has(edge.source) && kept.has(edge.target))
  return { version: now.version, nodes, edges }
}

/**
 * The save that turns the stored definition `now` into `wanted`, or null when they are the same. A card or arrow the
 * server no longer has comes back under a new key; `renamed` tells which (old key -> `tmp_` key).
 */
export function restoringContent(
  wanted: FlowWholeDefinition, now: FlowWholeDefinition, newKey: () => string,
): { content: FlowDraftContent; renamed: Record<string, string> } | null {
  const renamed: Record<string, string> = {}
  const cards = new Set(now.nodes.map((node) => node.key))
  const arrows = new Map(now.edges.map((edge) => [edge.key, edge] as const))
  for (const node of wanted.nodes) if (!cards.has(node.key)) renamed[node.key] = newKey()
  const stored = (edge: FlowWholeDefinition['edges'][number]) => {
    const same = arrows.get(edge.key)
    return same?.source === edge.source && same.target === edge.target
  }
  for (const edge of wanted.edges) if (!stored(edge)) renamed[edge.key] = newKey()
  if (!Object.keys(renamed).length && wanted.nodes.length === now.nodes.length && wanted.edges.length === now.edges.length) return null
  const name = to(renamed)
  return {
    renamed,
    content: {
      nodes: wanted.nodes.map(({ discarded, ...node }) => {
        const isNew = !!renamed[node.key]
        return {
          ...node, key: name(node.key), isNew, subflowKey: node.subflowKey === null ? null : name(node.subflowKey),
          ...(isNew && discarded ? { discardedFrom: node.key } : {}),
        }
      }),
      edges: wanted.edges.map((edge) => ({ key: name(edge.key), isNew: !!renamed[edge.key], source: name(edge.source), target: name(edge.target) })),
    },
  }
}
