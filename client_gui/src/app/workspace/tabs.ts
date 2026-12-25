// The tabs of the workspace: the one place that says which tabs there are and what each of them is.
// Adding a tab or changing one is done here; the store (workspace.ts), the frame and the taskbar only read this list.
// The current address of an open tab is state, not a definition: `WorkspaceTab.route` in workspace.ts.
import { KIND_ICONS } from '@/core/overlay/modelessRegistry'
import { DESIGNER_PANE, paneHolds, SETTINGS_PANE } from '@/core/overlay/panes'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import { canOpenProjectSettings } from '@/features/settings/routing'
import { GIT_TAB, stationConflicts } from './gitStation'

export type WorkspaceTabKey = 'designer' | 'project' | 'git' | 'ai' | 'settings'

export interface WorkspaceTabDef {
  key: WorkspaceTabKey
  /** i18n key of the name. */
  label: string
  /** A 24px line path (stroke only), as the taskbar's other icons. */
  icon: string
  /** The address a tab opens on when it has none yet. */
  home: string
  /** Whether a screen address can be shown in this tab. An address goes to the first tab of the list that takes it. */
  accepts: (path: string) => boolean
  /** The menu cannot open the tab now. */
  disabled?: () => boolean
  /** Asked before the menu opens the tab; on `false` the Designer's pinned button `instead` (core/overlay/taskbarPort) acts. */
  canOpen?: () => Promise<boolean>
  instead?: string
  /** Asked before × closes the tab; `false` keeps it open. */
  canClose?: () => boolean | Promise<boolean>
  /** A mark on the icon while the tab has something unsaved. */
  dirty?: () => boolean
  /** A number on the icon; 0 draws none. */
  count?: () => number
}

const under = (base: string) => (path: string): boolean => path === base || path.startsWith(`${base}/`)

export const WORKSPACE_TABS: readonly WorkspaceTabDef[] = [
  {
    key: DESIGNER_PANE,
    label: 'gui.nav.designer.title',
    icon: 'M3 4.5h8v6H3z M13 13.5h8v6h-8z M7 10.5v6h6',
    home: '/designer',
    accepts: under('/designer'),
  },
  {
    key: 'project',
    label: 'gui.nav.projects.title',
    icon: 'M3 6.5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z',
    home: '/settings/project',
    accepts: under('/settings/project'),
    // Who may not see the project screens gets the project window, as from the pinned [Open project].
    canOpen: canOpenProjectSettings,
    instead: 'project',
  },
  {
    key: GIT_TAB,
    label: 'gui.git.station.title',
    icon: KIND_ICONS.git,
    // Outside the workspace this address keeps its own screen; the frame draws the station in the tab.
    home: '/git',
    accepts: under('/git'),
    disabled: () => designerTaskbarPort.projectId === null,
    count: () => stationConflicts.value,
  },
  {
    key: 'ai',
    label: 'gui.nav.ai.title',
    icon: 'M12 3l2 6.5 6.5 2.5-6.5 2.5L12 21l-2-6.5L3.5 12 10 9.5z',
    home: '/ai',
    accepts: under('/ai'),
  },
  {
    key: SETTINGS_PANE,
    label: 'gui.taskbar.settings',
    icon: 'M4 7h9 M17 7h3 M15 5v4 M4 12h3 M11 12h9 M9 10v4 M4 17h9 M17 17h3 M15 15v4',
    home: '/settings',
    accepts: under('/settings'),
    // The screens with unsaved edits hold the tab (features/settings useUnsavedLeaveGuard); × asks on their own screen.
    dirty: () => paneHolds(SETTINGS_PANE),
  },
]

export function tabDef(key: WorkspaceTabKey): WorkspaceTabDef {
  return WORKSPACE_TABS.find((def) => def.key === key)!
}

export function isTabKey(value: unknown): value is WorkspaceTabKey {
  return WORKSPACE_TABS.some((def) => def.key === value)
}
