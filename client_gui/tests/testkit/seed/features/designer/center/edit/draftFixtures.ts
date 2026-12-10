// Draft nodes, draft models and card moves shared by the draft editor specs.
import type { DraftModel, DraftNode } from '@/features/designer/center/edit/draftModel'
import type { NodeMove } from '@/features/designer/center/edit/editHistory'

/** A draft node of the given key at `x` / `y`; a `tmp_` key is a node not stored yet. */
export function draftNode(key: string, x = 0, y = 320, docType = 'D'): DraftNode {
  return {
    key, isNew: key.startsWith('tmp_'), nodeType: 'document', docType, paletteItemId: null, label: docType,
    assignee: null, kind: 'design', x, y,
  }
}

/** A draft of the given node keys and of edges as `[source, target]` pairs (keys `ge_0`, `ge_1`, ...). */
export function draftModel(keys: string[], edges: Array<[string, string]> = []): DraftModel {
  return {
    nodes: keys.map((key) => draftNode(key)),
    edges: edges.map(([source, target], i) => ({ key: `ge_${i}`, isNew: false, source, target })),
  }
}

export const keysOf = (model: DraftModel) => model.nodes.map((node) => node.key)

/** A card moved by one action, from `from` to `to`. */
export function moveOf(nodeId: string, from: [number, number], to: [number, number]): NodeMove {
  return { nodeId, from: { x: from[0], y: from[1] }, to: { x: to[0], y: to[1] } }
}
