// Line icons of the Designer taskbar, drawn here from a few strokes on a 24px grid (no OS, font or icon-set artwork).
// One per pinned button and menu item; the ones per window kind are beside the kinds (core/overlay/modelessRegistry).
import { KIND_ICONS, ring } from '@/core/overlay/modelessRegistry'

// [Git] and [Search] are not pinned: Git stays in its own tab, search in the header box.
// [Files] right after [Terminal] — opens the File tool of the right Dock (a window at first).
export type TaskbarPin = 'project' | 'attachments' | 'terminal' | 'files'
export const TASKBAR_PINS: readonly TaskbarPin[] = ['project', 'attachments', 'terminal', 'files']

export { KIND_ICONS }

export const PIN_ICONS: Record<TaskbarPin, string> = {
  project: KIND_ICONS.project,
  // a clip
  attachments: 'M15.5 7.5l-6.4 6.4a1.8 1.8 0 0 0 2.5 2.5l6.7-6.7a3.6 3.6 0 0 0-5.1-5.1l-6.9 6.9a5.4 5.4 0 0 0 7.6 7.6l5.6-5.6',
  terminal: KIND_ICONS.terminal,
  // a folder with two file lines — the [Files] pin
  files: 'M3 6.5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M7.5 12h9 M7.5 15.5h6',
}

// FlowGate's own marks for the [Menu] button and the designer item: canvas cards joined by edges, drawn the way the
// canvas draws them (square-cornered links), rather than the 2x2 / 3x3 squares other desktops use.
// [Menu]: one card linked to two cards.
export const MENU_ICON = 'M3 9.5h6v5H3z M15 4h6v5h-6z M15 15h6v5h-6z M9 12h3 M12 6.5v11 M12 6.5h3 M12 17.5h3'
/** The three-line mark of the FlowGate style's named [Menu] button. */
export const MENU_LINES_ICON = 'M4 7h16 M4 12h16 M4 17h16'
// Designer: two cards with one link between them.
export const CANVAS_ICON = 'M3 4.5h8v6H3z M13 13.5h8v6h-8z M7 10.5v6h6'

// Menu items, in the same strokes as above (no font symbols, which take the look of the OS font).
export const MENU_CARD_ICONS = {
  // a four-pointed spark
  'my-ai': KIND_ICONS.ai,
  // My card management: two cards, one over the other
  cards: 'M4 8h12v12H4z M8 4h12v12h-4',
  // Preferences: a gear — a ring with eight teeth
  preferences: `${ring(12, 12, 3)} M12 3v2.5 M12 18.5V21 M3 12h2.5 M18.5 12H21 M5.6 5.6l1.8 1.8 M16.6 16.6l1.8 1.8 M18.4 5.6l-1.8 1.8 M7.4 16.6l-1.8 1.8`,
  // a circle split down the middle, one half striped
  theme: `${ring(12, 12, 8)} M12 4v16 M12 8h3.5 M12 12h8 M12 16h3.5`,
  // a robot head
  agents: 'M6 8.5h12v10H6z M12 4.5v4 M9.5 12.5v1.5 M14.5 12.5v1.5 M3.5 12v3.5 M20.5 12v3.5',
  // a question mark in a ring
  help: `${ring(12, 12, 8.5)} M9.6 9.6a2.5 2.5 0 1 1 3.6 2.3c-.8.4-1.2.9-1.2 1.8 M12 16.6v.1`,
} as const
export type MenuIconKey = keyof typeof MENU_CARD_ICONS

/** Beside a menu item that leaves the app for a new browser tab: a box with an arrow going out of it. */
export const NEW_TAB_ICON = 'M14 4h6v6 M20 4l-9 9 M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'
