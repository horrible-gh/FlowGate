// S3 — connection pre-check ("Connection rule pre-check"): while the user
// drags a connection, tell at once whether the draft would take it, with the server validator's
// own criteria (L0009 §2.5). The server stays the judge (validation / confirmation).
//
// - refused: an end that is not a node of the editable draft (document, slot or revision nodes
//   have no definition to connect), or a second edge between the same two nodes (always a
//   `duplicate_edge` error).
// - allowed with warnings: structures whose execution rule is still undecided — a
//   branch (Q-2), a join (Q-4) or a cycle (Q-6). They can be saved in a draft but block
//   confirmation until the rule is decided (`rule_undecided`).
// - refused, a card connected to itself (`self_edge`). Since the earlier change every cycle is a
//   validation error (rule 4), and the Canvas never draws a self edge (vueFlowMapping), so one taken here could
//   neither be seen nor removed while it kept the draft from being confirmed — no run of the Flow started.
// - refused, what the start and end card of a subflow allow no arrow for (`frame`, innerConnections.ts).
import type { DraftModel } from './draftModel'
import { frameRefuses } from './innerConnections'

// (the Center session's, not this pre-check's): `locked` — the Flow's run is running, paused or
// stopping; `protected` — the target is a done / open / review node, whose incoming lines never change.
// `discarded` — an end is a discarded card, which takes no new arrow in or out (the server refuses it too).
export type ConnectionRefusal = 'not_editable' | 'duplicate' | 'self_edge' | 'locked' | 'protected' | 'discarded' | 'frame'
export type ConnectionWarning = 'branch' | 'join' | 'cycle'

export type ConnectionCheck =
  | { readonly ok: true; readonly warnings: readonly ConnectionWarning[] }
  | { readonly ok: false; readonly reason: ConnectionRefusal }

function reaches(model: DraftModel, from: string, to: string): boolean {
  const seen = new Set<string>([from])
  const stack = [from]
  while (stack.length) {
    const cur = stack.pop()!
    if (cur === to) return true
    for (const edge of model.edges) {
      if (edge.source === cur && !seen.has(edge.target)) {
        seen.add(edge.target)
        stack.push(edge.target)
      }
    }
  }
  return false
}

export function checkConnection(model: DraftModel, source: string, target: string): ConnectionCheck {
  const keys = new Set(model.nodes.map((n) => n.key))
  if (!keys.has(source) || !keys.has(target)) return { ok: false, reason: 'not_editable' }
  if (source === target) return { ok: false, reason: 'self_edge' }
  if (model.edges.some((e) => e.source === source && e.target === target)) return { ok: false, reason: 'duplicate' }
  if (frameRefuses(model, source, target)) return { ok: false, reason: 'frame' }
  const warnings: ConnectionWarning[] = []
  if (model.edges.some((e) => e.source === source)) warnings.push('branch')
  if (model.edges.some((e) => e.target === target)) warnings.push('join')
  if (reaches(model, target, source)) warnings.push('cycle')
  return { ok: true, warnings }
}
