import { afterEach, beforeEach, expect, it } from 'vitest'
import { setPanes } from '@/core/overlay/panes'
import { draftGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import { measuredCanvas, mountCanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'
import { settle } from '@testkit/time/settle'

const OPEN = ['designer', 'settings']

beforeEach(() => { measuredCanvas() })
afterEach(() => { setPanes(null) })

/** Press and release Space on the page outside the Canvas; whether the page's own Space (scrolling) was taken away. */
function spaceTaken(): boolean {
  const init = { key: ' ', code: 'Space', bubbles: true, cancelable: true }
  const down = new KeyboardEvent('keydown', init)
  document.body.dispatchEvent(down)
  document.body.dispatchEvent(new KeyboardEvent('keyup', init))
  return down.defaultPrevented
}

it('FlowCanvas leaves Space to the shown tab while the Designer is hidden, and takes it again on return', async () => {
  setPanes('designer', OPEN)
  await mountCanvasScreen({ graph: draftGraph() })
  expect(spaceTaken()).toBe(true)

  setPanes('settings', OPEN)
  await settle()
  expect(spaceTaken()).toBe(false)

  setPanes('designer', OPEN)
  await settle()
  expect(spaceTaken()).toBe(true)
})
