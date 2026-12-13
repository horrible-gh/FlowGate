// F178-4: an orphan empty document card - a free document card (on no card line, so no Graph definition and no v0.1
// slot) of a Graph / unassigned Flow whose body the server read as not written. Its Delete is the server's document
// delete. A conversation (CH) and any card with a written or unknown body is never one.
import type { FlowGraphNode } from './flowGraph'

export function isOrphanEmptyDocument(node: FlowGraphNode, ownership: string | null | undefined): boolean {
  const document = node.document
  return !!document && !node.definition && !node.slot
    && (ownership === 'graph' || ownership === 'unassigned')
    && document.hasBody === false
    && document.typeCode?.toUpperCase() !== 'CH'
    && document.status !== 'cancelled'
}
