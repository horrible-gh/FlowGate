// What the workspace taskbar, the Project tab and the Git station need of the Designer screen. They are not inside the Designer: the Designer
// puts its part here while it is on the page, and they read it.
import { shallowReactive } from 'vue'

export interface DesignerTaskbarPort {
  /** A Flow is open, so the pinned buttons about a Flow can act. */
  hasFlow: boolean
  /** The project the Designer shows, which the Git station follows. */
  projectId: string | null
  /** Runs a pinned button; null while no Designer is on the page. */
  pin: ((key: string) => void) | null
  /** Activates an open Flow tab of the Project, if it has one (the Project tab's "Open in Designer"); null like `pin`. */
  showProject: ((projectId: string) => void) | null
  /** The Git station has changed the repository: the Designer's Git tool reads it again; null like `pin`. */
  gitChanged: (() => void) | null
}

export const designerTaskbarPort = shallowReactive<DesignerTaskbarPort>({
  hasFlow: false, projectId: null, pin: null, showProject: null, gitChanged: null,
})
