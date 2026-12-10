// The Designer shell mounted in a window of a known size, and the handle drags and readers the Dock size specs share.
import type { VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { resetRightDockToolsForTest } from '@/features/designer/shell/rightDockTools'
import { resetDesignerViewSettingsForTest } from '@/features/settings/preferences/designerViewSettings'
import { resetRightDockSettingsForTest } from '@/features/settings/preferences/rightDockSettings'
import type { ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { flowCanvasReplies } from '@testkit/seed/features/designer/flowCanvasReplies'
import {
  byTest,
  canvasEnvironment,
  mountDesignerShell,
  serveShellProject,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import { dockSettingsServer, type DockSettingsServer } from '@testkit/seed/features/designer/shell/dockSettingsReplies'

export interface WindowSize {
  width: number
  height: number
}

/**
 * Register what the shell reads: the project tree, git status, the Flow canvas and the person's settings. Any other read
 * is answered "not found", as the shell tolerates it. The page-wide state of the right tools and of the saved tab
 * switches goes back to a fresh page. Call it before mounting, once per test.
 */
export function serveSizedShell(stored: Record<string, unknown> | null = {}): DockSettingsServer {
  resetRightDockToolsForTest()
  resetDesignerViewSettingsForTest()
  resetRightDockSettingsForTest()
  apiFake.on('GET /api/v1/*', notFound())
  serveShellProject()
  flowCanvasReplies()
  return dockSettingsServer(stored)
}

/** Give the Body its width and the Center column its height, the way a laid-out screen reports them. */
function setWindowSize(wrapper: VueWrapper, { width, height }: WindowSize): void {
  Object.defineProperty(byTest(wrapper, 'designer-body').element, 'clientWidth', { configurable: true, value: width })
  Object.defineProperty(byTest(wrapper, 'designer-center-column').element, 'clientHeight', { configurable: true, value: height })
}

/** The window is now this size: set it and let the size observers of the Body and the Center column report it. */
export async function resizeShellWindow(wrapper: VueWrapper, observers: ResizeObserverFake, size: WindowSize): Promise<void> {
  setWindowSize(wrapper, size)
  observers.resize(byTest(wrapper, 'designer-body').element, size)
  observers.resize(byTest(wrapper, 'designer-center-column').element, size)
  await nextTick()
}

/**
 * Mount the shell for the project Alpha. With a size, the window is that size before anything is dragged; `null` leaves
 * it unmeasured.
 */
export async function mountSizedShell(size: WindowSize | null = { width: 1600, height: 900 }): Promise<{ wrapper: VueWrapper; observers: ResizeObserverFake }> {
  const observers = canvasEnvironment()
  const wrapper = await mountDesignerShell('p')
  if (size) await resizeShellWindow(wrapper, observers, size)
  return { wrapper, observers }
}

/** A primary-button drag of a resize handle by (dx, dy); `release` false keeps the button down. */
export async function dragHandle(wrapper: VueWrapper, handle: string, dx: number, dy: number, release = true): Promise<void> {
  const start = { clientX: 500, clientY: 500 }
  byTest(wrapper, handle).element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0, ...start }))
  document.dispatchEvent(new MouseEvent('mousemove', { clientX: start.clientX + dx, clientY: start.clientY + dy }))
  if (release) document.dispatchEvent(new MouseEvent('mouseup'))
  await settle(3)
}

/** The width of the left Dock as the Body draws it. */
export const leftWidth = (wrapper: VueWrapper): number => Number(byTest(wrapper, 'designer-body').attributes('data-left-width'))

/** The width of the right Dock as the Body draws it. */
export const rightWidth = (wrapper: VueWrapper): number => Number(byTest(wrapper, 'designer-body').attributes('data-right-width'))

/** The grid columns of the Body. */
export const bodyColumns = (wrapper: VueWrapper): string => (byTest(wrapper, 'designer-body').element as HTMLElement).style.gridTemplateColumns

/** The height of the bottom Dock as the Center column draws it, e.g. `320px`. */
export const bottomHeight = (wrapper: VueWrapper): string => (byTest(wrapper, 'designer-bottom-dock').element as HTMLElement).style.height
