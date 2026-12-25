// What the workspace taskbar needs of the Designer screen. The bar is drawn under every tab, so it is not inside the
// Designer: the Designer puts its part here while it is on the page, and the bar's owner reads it.
import { shallowReactive } from 'vue'

export interface DesignerTaskbarPort {
  /** A Flow is open, so the pinned buttons about a Flow can act. */
  hasFlow: boolean
  /** Runs a pinned button; null while no Designer is on the page. */
  pin: ((key: string) => void) | null
}

export const designerTaskbarPort = shallowReactive<DesignerTaskbarPort>({ hasFlow: false, pin: null })
