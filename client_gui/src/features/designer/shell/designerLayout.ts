// Designer Shell layout state.
//
// Screen state owned by one DesignerShell instance: which left Explorer is showing, whether
// the left Dock is collapsed, and the Dock sizes the Body / CenterColumn apply. It is not a
// Pinia store. Children receive it as props and ask the Shell to change it through events.
//
// The three Dock sizes (leftWidth / rightWidth /
// bottomHeight) are saved per person through the project store (/me/ui-settings) — when a
// resize handle is let go and on the Window › Reset window layout menu item — and read back when the Designer opens.
// The tabs and the collapsed flags are not saved: they start again from the initial values.
// These fields always hold the size the person chose. When the window has no room for it the
// Body / CenterColumn draw it smaller (fitDockWidths / fitBottomHeight) and leave these fields
// alone, so a larger window shows the chosen size again.
//
// The sizes are initial proposals to review on the real screen (0025-R §11), not final UX
// values. the earlier change: the Body / CenterColumn resize handles change these same fields
// (leftWidth / rightWidth / bottomHeight) within the bounds below.
// the bottom Dock grew from 200 to 300px so the Inspector (0035 v7: 72px
// header + tabs above its content) keeps a usable Content area next to the Canvas.
// The bottom Dock keeps its established 320px initial height for Inspector content.
// the right Dock became the Tool Panel; which tool it shows is layout state
// too, so the choice survives a collapse the same way the left Explorer mode does.

// F163-6: the left Dock shows the Project Explorer only (the File Explorer moved to the right). 'file' stays in the type
// because it is still a saved tab key (designer_tab_hidden_file); it is no longer a mode the Dock can show.
export type DesignerLeftMode = 'project' | 'file'

export const DESIGNER_LEFT_MODES: readonly DesignerLeftMode[] = ['project']

/** flowgate.v02.0037 — the right Tool Panel tabs with a Preferences 「탭 보이기」 switch, in key order (대화 / 팔레트 / Git). */
export type DesignerRightTool = 'palette' | 'conversation' | 'git'

export const DESIGNER_RIGHT_TOOLS: readonly DesignerRightTool[] = ['conversation', 'palette', 'git']

/**
 * F163-4: the four right tools — the three above and the File tool. Their tab order, floating windows and the File
 * tool's open state are in rightDockTools.ts; this is the fixed key order (the default tab order, F163-1 §4).
 */
export type DesignerRightDockTool = DesignerRightTool | 'file'

export const DESIGNER_RIGHT_DOCK_TOOLS: readonly DesignerRightDockTool[] = ['conversation', 'palette', 'git', 'file']

export interface DesignerLayoutState {
  activeLeftMode: DesignerLeftMode
  leftCollapsed: boolean
  /** Expanded left Dock width in px. Kept while collapsed. */
  leftWidth: number
  /** The right Tool Panel tab the person chose (F163-4: any of the four tools). */
  activeRightTool: DesignerRightDockTool
  /** No trigger yet (Right collapse UI is a later group); the Body already honours it. */
  rightCollapsed: boolean
  rightWidth: number
  bottomHeight: number
  /**
   * F160-4: every tab of the left / right Dock is turned off in the Preferences window, so the Dock is folded (drawn as its
   * rail) whatever `leftCollapsed` / `rightCollapsed` say — they keep the person's own choice, so turning a tab on again
   * puts the Dock back as it was. The Shell sets these from the saved tab choice; they are not part of
   * DESIGNER_LAYOUT_DEFAULTS. F163-5: Window › Reset window layout turns every tab on again (useDockSizes
   * `resetWindowLayout`), so after it they follow back to false (the right Dock has its three tabs again).
   */
  leftTabsOff?: boolean
  rightTabsOff?: boolean
}

/** Width of a collapsed Dock (the rail that keeps the expand button). */
export const DESIGNER_RAIL_WIDTH = 40
/** The Center column never shrinks below this; the Docks are drawn smaller first (fitDockWidths),
 *  and below both Dock minimums the Body scrolls sideways. */
export const DESIGNER_CENTER_MIN_WIDTH = 360

/**
 * the bottom Dock splits Inspector 7: Minimap 3 (v7). The Inspector
 * track never drops below this, so at the 360px Center minimum it still holds every v7 tab
 * (see inspectorTabStripMinWidth); the Minimap placeholder gives way first.
 */
export const DESIGNER_BOTTOM_INSPECTOR_MIN_WIDTH = 264
export const DESIGNER_BOTTOM_MINIMAP_MIN_WIDTH = 96

/** grid-template-columns of the bottom Dock: Inspector | Minimap. */
export const DESIGNER_BOTTOM_DOCK_COLUMNS =
  `minmax(${DESIGNER_BOTTOM_INSPECTOR_MIN_WIDTH}px, 7fr) minmax(${DESIGNER_BOTTOM_MINIMAP_MIN_WIDTH}px, 3fr)`

export const DESIGNER_LAYOUT_DEFAULTS: Readonly<DesignerLayoutState> = Object.freeze({
  activeLeftMode: 'project',
  leftCollapsed: false,
  leftWidth: 280,
  activeRightTool: 'conversation',
  rightCollapsed: false,
  rightWidth: 300,
  bottomHeight: 320,
})

export function createDesignerLayout(): DesignerLayoutState {
  return { ...DESIGNER_LAYOUT_DEFAULTS }
}

/**
 * drag resize bounds. A Dock never goes below its minimum; it only grows
 * while the Center keeps DESIGNER_CENTER_MIN_WIDTH (the Workspace DESIGNER_WORKSPACE_MIN_HEIGHT
 * above the bottom Dock). When there is no such room left (a narrow window) the Dock can still
 * shrink but not grow past its current size, and the Body scrolls sideways as before.
 */
export const DESIGNER_LEFT_MIN_WIDTH = 200
export const DESIGNER_RIGHT_MIN_WIDTH = 240
export const DESIGNER_BOTTOM_MIN_HEIGHT = 160
export const DESIGNER_WORKSPACE_MIN_HEIGHT = 160

/** `size` kept within [min, max(min, room, current)], in whole px. */
export function clampDockSize(size: number, min: number, room: number, current: number): number {
  const max = Math.max(min, room, current)
  return Math.round(Math.min(Math.max(size, min), max))
}

/** Left Dock width for a drag to `width`, in a Body `bodyWidth` px wide. */
export function clampLeftWidth(layout: DesignerLayoutState, width: number, bodyWidth: number): number {
  const room = bodyWidth - rightColumnWidth(layout) - DESIGNER_CENTER_MIN_WIDTH
  return clampDockSize(width, DESIGNER_LEFT_MIN_WIDTH, room, layout.leftWidth)
}

/** Right Dock width for a drag to `width`, in a Body `bodyWidth` px wide. */
export function clampRightWidth(layout: DesignerLayoutState, width: number, bodyWidth: number): number {
  const room = bodyWidth - leftColumnWidth(layout) - DESIGNER_CENTER_MIN_WIDTH
  return clampDockSize(width, DESIGNER_RIGHT_MIN_WIDTH, room, layout.rightWidth)
}

/** Bottom Dock height for a drag to `height`, in a Center column `columnHeight` px high. */
export function clampBottomHeight(layout: DesignerLayoutState, height: number, columnHeight: number): number {
  const room = columnHeight - DESIGNER_WORKSPACE_MIN_HEIGHT
  return clampDockSize(height, DESIGNER_BOTTOM_MIN_HEIGHT, room, layout.bottomHeight)
}

/** The three saved Dock sizes, in px. */
export interface DesignerDockSizes {
  leftWidth: number
  rightWidth: number
  bottomHeight: number
}

/** The largest size the server keeps (ui_settings_service.DESIGNER_SIZE_MAX). */
export const DESIGNER_DOCK_SIZE_MAX = 4000

export const DESIGNER_DOCK_SIZE_DEFAULTS: Readonly<DesignerDockSizes> = Object.freeze({
  leftWidth: DESIGNER_LAYOUT_DEFAULTS.leftWidth,
  rightWidth: DESIGNER_LAYOUT_DEFAULTS.rightWidth,
  bottomHeight: DESIGNER_LAYOUT_DEFAULTS.bottomHeight,
})

const DOCK_SIZE_MINIMUMS: Readonly<DesignerDockSizes> = Object.freeze({
  leftWidth: DESIGNER_LEFT_MIN_WIDTH,
  rightWidth: DESIGNER_RIGHT_MIN_WIDTH,
  bottomHeight: DESIGNER_BOTTOM_MIN_HEIGHT,
})

export function dockSizesOf(layout: DesignerDockSizes): DesignerDockSizes {
  return { leftWidth: layout.leftWidth, rightWidth: layout.rightWidth, bottomHeight: layout.bottomHeight }
}

export function sameDockSizes(a: DesignerDockSizes, b: DesignerDockSizes): boolean {
  return a.leftWidth === b.leftWidth && a.rightWidth === b.rightWidth && a.bottomHeight === b.bottomHeight
}

/** A size that came from outside (the server): a whole number within its range, else the default. */
export function normalizeDockSize(key: keyof DesignerDockSizes, value: unknown): number {
  if (typeof value !== 'number' || !Number.isInteger(value)) return DESIGNER_DOCK_SIZE_DEFAULTS[key]
  if (value < DOCK_SIZE_MINIMUMS[key] || value > DESIGNER_DOCK_SIZE_MAX) return DESIGNER_DOCK_SIZE_DEFAULTS[key]
  return value
}

/** The sizes the store read from the server; a missing or strange value is its default (R §2.3). */
export function dockSizesFromStored(stored: { leftWidth: unknown; rightWidth: unknown; bottomHeight: unknown }): DesignerDockSizes {
  return {
    leftWidth: normalizeDockSize('leftWidth', stored.leftWidth),
    rightWidth: normalizeDockSize('rightWidth', stored.rightWidth),
    bottomHeight: normalizeDockSize('bottomHeight', stored.bottomHeight),
  }
}

/** Which Dock keeps its width while the other gives way first; null = both give way in proportion. */
export type DesignerFitKeep = 'left' | 'right' | null

/**
 * The left / right column widths to draw in a Body
 * `bodyWidth` px wide. When the chosen widths and the Center minimum do not fit, the expanded
 * Docks are drawn smaller, never below their minimums; a collapsed Dock (its rail) is not
 * changed. Narrower than both minimums the Body scrolls sideways as before. `bodyWidth` 0 means
 * "not measured yet" and changes nothing. Only what is drawn changes — never the chosen widths.
 */
export function fitDockWidths(
  left: number,
  right: number,
  leftExpanded: boolean,
  rightExpanded: boolean,
  bodyWidth: number,
  keep: DesignerFitKeep = null,
): { left: number; right: number } {
  const excess = left + right + DESIGNER_CENTER_MIN_WIDTH - bodyWidth
  if (!(bodyWidth > 0) || excess <= 0) return { left, right }
  const leftSlack = leftExpanded ? Math.max(0, left - DESIGNER_LEFT_MIN_WIDTH) : 0
  const rightSlack = rightExpanded ? Math.max(0, right - DESIGNER_RIGHT_MIN_WIDTH) : 0
  let leftTake: number
  let rightTake: number
  if (keep === 'left') {
    rightTake = Math.min(excess, rightSlack)
    leftTake = Math.min(excess - rightTake, leftSlack)
  } else if (keep === 'right') {
    leftTake = Math.min(excess, leftSlack)
    rightTake = Math.min(excess - leftTake, rightSlack)
  } else if (leftSlack + rightSlack <= excess) {
    leftTake = leftSlack
    rightTake = rightSlack
  } else {
    leftTake = Math.min(leftSlack, Math.round((excess * leftSlack) / (leftSlack + rightSlack)))
    rightTake = Math.min(rightSlack, excess - leftTake)
  }
  return { left: Math.round(left - leftTake), right: Math.round(right - rightTake) }
}

/**
 * The Bottom Dock height to draw in a Center column `columnHeight` px
 * high: the chosen height, or what the Workspace minimum leaves (never below the Dock minimum).
 * `columnHeight` 0 means "not measured yet" and changes nothing.
 */
export function fitBottomHeight(height: number, columnHeight: number): number {
  if (!(columnHeight > 0)) return height
  return Math.min(height, Math.max(DESIGNER_BOTTOM_MIN_HEIGHT, Math.round(columnHeight - DESIGNER_WORKSPACE_MIN_HEIGHT)))
}

/** Whether the left Dock is drawn as its rail: collapsed by the person, or with every tab turned off (F160-4). */
export function leftFolded(layout: DesignerLayoutState): boolean {
  return layout.leftCollapsed || layout.leftTabsOff === true
}

/** Whether the right Dock is drawn as its rail: collapsed by the person, or with every tab turned off (F160-4). */
export function rightFolded(layout: DesignerLayoutState): boolean {
  return layout.rightCollapsed || layout.rightTabsOff === true
}

/** Width the Body gives the left column for the current state. */
export function leftColumnWidth(layout: DesignerLayoutState): number {
  return leftFolded(layout) ? DESIGNER_RAIL_WIDTH : layout.leftWidth
}

/** Width the Body gives the right column for the current state. */
export function rightColumnWidth(layout: DesignerLayoutState): number {
  return rightFolded(layout) ? DESIGNER_RAIL_WIDTH : layout.rightWidth
}

// --- tab visibility (F160-4) ---------------------------------------------------------------------
// The tabs the person turned off in the Preferences window (true = hidden). A hidden tab is not drawn and cannot be chosen;
// `activeLeftMode` / `activeRightTool` keep what the person chose, so the tab comes back to its place when turned on again.

/** The five tabs by name — the left Explorer modes and the right Tool Panel tools. */
export type DesignerTabKey = DesignerLeftMode | DesignerRightTool

/** Which tabs are turned off (a tab left out is shown). */
export type DesignerHiddenTabs = Readonly<Partial<Record<DesignerTabKey, boolean>>>

/** The left Explorer modes still shown, in display order. */
export function visibleLeftModes(hidden: DesignerHiddenTabs): DesignerLeftMode[] {
  return DESIGNER_LEFT_MODES.filter((mode) => hidden[mode] !== true)
}

/** The right Tool Panel tools still shown, in display order. */
export function visibleRightTools(hidden: DesignerHiddenTabs): DesignerRightTool[] {
  return DESIGNER_RIGHT_TOOLS.filter((tool) => hidden[tool] !== true)
}

/** The Explorer mode to show: the chosen one, or the first one still shown when the chosen one is turned off. */
export function shownLeftMode(chosen: DesignerLeftMode, hidden: DesignerHiddenTabs): DesignerLeftMode {
  const visible = visibleLeftModes(hidden)
  return visible.includes(chosen) ? chosen : (visible[0] ?? chosen)
}

/**
 * The Tool Panel tool to show: the chosen one, or the first one still shown when the chosen one is turned off.
 * F163-4: the right Dock itself draws its tabs from rightDockTools.ts (`shownDockTool`); this stays for the Window menu.
 */
export function shownRightTool(chosen: DesignerRightDockTool, hidden: DesignerHiddenTabs): DesignerRightDockTool {
  const visible = visibleRightTools(hidden)
  return (visible as readonly DesignerRightDockTool[]).includes(chosen) ? chosen : (visible[0] ?? chosen)
}
