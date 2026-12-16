// The Vue Flow instance of an open Canvas: where a card is shown and a drag that holds a card.
import { useVueFlow, type GraphNode } from '@vue-flow/core'
import { settle } from '@testkit/time/settle'

/** The Vue Flow instance of the Canvas of Flow `flowId`. */
export const flowOf = (flowId: string) => useVueFlow(`designer-canvas:${flowId}`)

/** Where Vue Flow shows the card `id` now, or null when it shows no such card. */
export function shownAt(flowId: string, id: string): { x: number; y: number } | null {
  const node = flowOf(flowId).findNode(id)
  return node ? { x: node.position.x, y: node.position.y } : null
}

/**
 * Grabs the card Vue Flow shows as `id` and keeps holding it: each move puts it where the pointer is and reports the
 * drag (the drag of Vue Flow follows the card it grabbed, under the id it grabbed it with); `drop` lets go.
 */
export function holdCard(flowId: string, id: string) {
  const flow = flowOf(flowId)
  const node = () => flow.findNode(id) as GraphNode
  const params = (event: MouseEvent) => ({ event, node: node(), nodes: [node()], intersections: undefined }) as never
  flow.emits.nodeDragStart(params(new MouseEvent('mousedown')))
  return {
    async moveTo(x: number, y: number) {
      node().position = { x, y }
      flow.emits.nodeDrag(params(new MouseEvent('mousemove')))
      await settle(4)
    },
    async drop() {
      flow.emits.nodeDragStop(params(new MouseEvent('mouseup')))
      await settle(4)
    },
  }
}
