// What the workspace taskbar and the Project tab need of the Designer screen. They are not inside the Designer: the Designer
// puts its part here while it is on the page, and they read it.
import { shallowReactive } from 'vue'

export interface DesignerTaskbarPort {
  /** A Flow is open, so the pinned buttons about a Flow can act. */
  hasFlow: boolean
  /** The Git station window is open (or minimized). */
  gitStationOpen: boolean
  /** Runs a pinned button, or the menu's Git station (`git-station`); null while no Designer is on the page. */
  pin: ((key: string) => void) | null
  /** Activates an open Flow tab of the Project, if it has one (the Project tab's "Open in Designer"); null like `pin`. */
  showProject: ((projectId: string) => void) | null
}

export const designerTaskbarPort = shallowReactive<DesignerTaskbarPort>({ hasFlow: false, gitStationOpen: false, pin: null, showProject: null })
