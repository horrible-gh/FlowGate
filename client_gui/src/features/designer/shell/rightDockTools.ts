// the four right tools (Conversation · Palette · Git · Files) as screen state — their tab order, which of them are out in a
// floating window, and whether the File tool is open. One state for the page (the Designer shows one right Dock), so the
// Dock, the floating windows and the [파일] button look at the same values.
//
// The server fields are `designer_right_tab_order` / `designer_right_tab_floating`; this file gives it the string forms (`orderToField` … `floatingFromField`) and nothing here sends a request
// itself. Closed: Conversation · Palette · Git use the Preferences 「Show tab」 switches (`hiddenTabs` / `setTabHidden`, saved as before);
// the File tool uses `fileOpen`, which is never saved. The old `designer_tab_hidden_file` is not read here.
// A tool keeps its place (tab / window) while closed, so opening it again puts it back where it was.
import { reactive } from 'vue'
import { hiddenTabs, setTabHidden } from '@/core/display/designerViewSettings'
import { connectRightDockScreen } from '@/core/display/rightDockSettings'
import { DESIGNER_RIGHT_DOCK_TOOLS, type DesignerRightDockTool } from './designerLayout'

/** Tab order at first and after Window › Reset window layout. */
export const RIGHT_TAB_ORDER_DEFAULT: readonly DesignerRightDockTool[] = Object.freeze([...DESIGNER_RIGHT_DOCK_TOOLS])
/** Tools out in a window at first: only the File tool. */
export const RIGHT_TAB_FLOATING_DEFAULT: readonly DesignerRightDockTool[] = Object.freeze(['file'] as DesignerRightDockTool[])

export interface RightDockToolsState {
  /** The four keys, each once, in tab order. */
  order: DesignerRightDockTool[]
  /** The keys out in a floating window, in the fixed key order (conversation, palette, git, file). */
  floating: DesignerRightDockTool[]
  /** Whether the File tool is open. Not saved: a new page starts with it closed. */
  fileOpen: boolean
  /**
   * The last "bring this tool forward" request (`seq` grows by one each time): the Dock selects the tool's tab, or raises
   * and restores its window. Asked by `openFile`, and by `setFloating` when a tool moves.
   */
  focus: { key: DesignerRightDockTool | null; seq: number }
}

export const rightDockTools = reactive<RightDockToolsState>({
  order: [...RIGHT_TAB_ORDER_DEFAULT],
  floating: [...RIGHT_TAB_FLOATING_DEFAULT],
  fileOpen: false,
  focus: { key: null, seq: 0 },
})

function isKey(value: unknown): value is DesignerRightDockTool {
  return typeof value === 'string' && (DESIGNER_RIGHT_DOCK_TOOLS as readonly string[]).includes(value)
}

/** The keys in the fixed key order (the stored form of `floating`). */
function inKeyOrder(keys: readonly DesignerRightDockTool[]): DesignerRightDockTool[] {
  return DESIGNER_RIGHT_DOCK_TOOLS.filter((key) => keys.includes(key))
}

/** Whether a tool is open: File by `fileOpen`, the others by the Preferences 「탭 보이기」 switch. */
export function isToolOpen(key: DesignerRightDockTool): boolean {
  return key === 'file' ? rightDockTools.fileOpen : hiddenTabs[key] !== true
}

/** Whether a tool's place is a floating window (it may be closed). */
export function isToolFloating(key: DesignerRightDockTool): boolean {
  return rightDockTools.floating.includes(key)
}

/** The tabs of the right Dock: open tools not out in a window, in tab order. None = the Dock is folded to its rail. */
export function dockedTools(): DesignerRightDockTool[] {
  return rightDockTools.order.filter((key) => isToolOpen(key) && !isToolFloating(key))
}

/** The floating windows on screen: open tools out in a window, in tab order. */
export function floatingTools(): DesignerRightDockTool[] {
  return rightDockTools.order.filter((key) => isToolOpen(key) && isToolFloating(key))
}

/** The tab to show: the chosen one while it is a tab, else the first tab left (`chosen` when there is none). */
export function shownDockTool(chosen: DesignerRightDockTool): DesignerRightDockTool {
  const docked = dockedTools()
  return docked.includes(chosen) ? chosen : (docked[0] ?? chosen)
}

/** Asks the Dock to bring a tool forward (select its tab, or raise its window). */
export function focusTool(key: DesignerRightDockTool): void {
  rightDockTools.focus = { key, seq: rightDockTools.focus.seq + 1 }
}

/** The tab the Dock shows (`shownDockTool`), or none when no tool is a tab (the Dock is its rail). For the Window menu's mark. */
export function shownDockTab(chosen: DesignerRightDockTool): DesignerRightDockTool | null {
  return dockedTools().length > 0 ? shownDockTool(chosen) : null
}

/**
 * A request to show a right tool (Window menu, a Host link such as `show-tool: git`): an open tool out in a window is
 * restored and raised (true); otherwise false and the caller opens the Dock on its tab as before.
 */
export function focusFloatingTool(key: DesignerRightDockTool): boolean {
  if (!isToolOpen(key) || !isToolFloating(key)) return false
  focusTool(key)
  return true
}

/** Moves `key` to `toIndex` of the full tab order (clamped); the others keep their order. */
export function moveTool(key: DesignerRightDockTool, toIndex: number): void {
  const from = rightDockTools.order.indexOf(key)
  if (from < 0) return
  const rest = rightDockTools.order.filter((k) => k !== key)
  const at = Math.max(0, Math.min(rest.length, Math.trunc(Number.isFinite(toIndex) ? toIndex : rest.length)))
  if (at === from) return
  rest.splice(at, 0, key)
  rightDockTools.order = rest
}

/** Puts a tool out in a floating window (`on`) or back into its place in the tab order. An open tool is brought forward. */
export function setFloating(key: DesignerRightDockTool, on: boolean): void {
  if (isToolFloating(key) !== on) {
    rightDockTools.floating = inKeyOrder(on ? [...rightDockTools.floating, key] : rightDockTools.floating.filter((k) => k !== key))
  }
  if (isToolOpen(key)) focusTool(key)
}

/** The tab's × / the window's ✕: File closes (not saved); the others turn their 「탭 보이기」 switch off (saved as before). */
export function closeTool(key: DesignerRightDockTool): void {
  if (key === 'file') rightDockTools.fileOpen = false
  else setTabHidden(key, true)
}

/** Opens the File tool in its last place (a window at first); already open, it is brought forward. */
export function openFile(): void {
  rightDockTools.fileOpen = true
  focusTool('file')
}

/**
 * Back to the first state: the default order, only File out in a window, File closed. The tabs closed through 「탭 보이기」
 * are turned on by the caller of Window › Reset window layout, which owns that save.
 */
export function resetRightDockTools(): void {
  rightDockTools.order = [...RIGHT_TAB_ORDER_DEFAULT]
  rightDockTools.floating = [...RIGHT_TAB_FLOATING_DEFAULT]
  rightDockTools.fileOpen = false
}

// --- the stored forms ----------------------------------------------------------------

/** `designer_right_tab_order`: the keys joined by commas. */
export function orderToField(order: readonly DesignerRightDockTool[]): string {
  return order.join(',')
}

/** A stored order: the four keys, each once; anything else is the default. */
export function orderFromField(value: unknown): DesignerRightDockTool[] {
  if (typeof value !== 'string') return [...RIGHT_TAB_ORDER_DEFAULT]
  const keys = value.split(',')
  const valid = keys.length === DESIGNER_RIGHT_DOCK_TOOLS.length
    && keys.every(isKey)
    && new Set(keys).size === keys.length
  return valid ? (keys as DesignerRightDockTool[]) : [...RIGHT_TAB_ORDER_DEFAULT]
}

/** `designer_right_tab_floating`: the keys in the fixed key order joined by commas ('' = none). */
export function floatingToField(floating: readonly DesignerRightDockTool[]): string {
  return inKeyOrder(floating).join(',')
}

/** A stored floating list: '' or keys without repeats; anything else is the default. Returned in the fixed key order. */
export function floatingFromField(value: unknown): DesignerRightDockTool[] {
  if (typeof value !== 'string') return [...RIGHT_TAB_FLOATING_DEFAULT]
  if (value === '') return []
  const keys = value.split(',')
  const valid = keys.every(isKey) && new Set(keys).size === keys.length
  return valid ? inKeyOrder(keys as DesignerRightDockTool[]) : [...RIGHT_TAB_FLOATING_DEFAULT]
}

connectRightDockScreen({
  defaultOf: (key) => (key === 'order' ? orderToField(RIGHT_TAB_ORDER_DEFAULT) : floatingToField(RIGHT_TAB_FLOATING_DEFAULT)),
  normalize: (key, value) => (key === 'order' ? orderToField(orderFromField(value)) : floatingToField(floatingFromField(value))),
  read: (key) => (key === 'order' ? orderToField(rightDockTools.order) : floatingToField(rightDockTools.floating)),
  write: (key, value) => {
    if (key === 'order') rightDockTools.order = orderFromField(value)
    else rightDockTools.floating = floatingFromField(value)
  },
})

/** For tests: back to the state of a fresh page. */
export function resetRightDockToolsForTest(): void {
  resetRightDockTools()
  rightDockTools.focus = { key: null, seq: 0 }
}
