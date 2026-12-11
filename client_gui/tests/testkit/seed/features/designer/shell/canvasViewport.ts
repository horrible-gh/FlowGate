// Moving the viewport of an open Flow's Canvas directly, as a pan or a wheel zoom would, for the specs of the view controls.
import { useVueFlow } from '@vue-flow/core'
import { settle } from '@testkit/time/settle'

/** Set the zoom of the Canvas of this Flow (origin at the top left) and wait until the Toolbar has followed. */
export async function setCanvasZoom(flowId: string, zoom: number): Promise<void> {
  await useVueFlow(`designer-canvas:${flowId}`).setViewport({ x: 0, y: 0, zoom })
  await settle(6)
}
