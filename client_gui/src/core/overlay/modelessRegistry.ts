import { computed, reactive, ref } from 'vue'

// What a window is about. The taskbar draws one line icon per kind so icon-only styles (modern, dock) can tell
// windows apart; a window that names no kind gets one from its kind colour, and 'window' when that is unknown too.
export const MODELESS_KINDS = ['document', 'history', 'change', 'note', 'question', 'git', 'merge', 'ai', 'test', 'settings', 'project', 'terminal', 'window'] as const
export type ModelessKind = typeof MODELESS_KINDS[number]
const KIND_BY_COLOR: Record<string, ModelessKind> = { '#4ba3ff': 'document', '#8b9bb2': 'history', '#52b788': 'git', '#a78bfa': 'ai', '#f0a23a': 'test', '#94a3b8': 'settings' }

// A circle as a path, so every icon is a single `d`.
export const ring = (x: number, y: number, r: number) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`

// One line icon per kind on a 24px grid, for the taskbar and, in the FlowGate style, the window's own title bar.
export const KIND_ICONS: Record<ModelessKind, string> = {
  // a page with a folded corner and two lines
  document: 'M6 3h8l4 4v14H6z M14 3v4h4 M9 12h6 M9 16h6',
  // a clock with a turning-back arrow
  history: `M4 12a8 8 0 1 0 2.4-5.7 M4 4v4h4 M12 8v4l3 2`,
  // plus over minus: a change set
  change: 'M12 4v8 M8 8h8 M8 17h8 M4 3h16v18H4z',
  // a note whose bottom corner is turned
  note: 'M5 4h14v10l-6 6H5z M13 20v-6h6 M8 8h8 M8 11h5',
  // a speech balloon with a question mark
  question: 'M4 5h16v11h-9l-4 4v-4H4z M10 9a2 2 0 1 1 2.6 1.9c-.4.2-.6.5-.6 1v.4 M12 14.2v.1',
  // two branches joined
  git: `${ring(7, 5, 2)} ${ring(7, 19, 2)} ${ring(17, 7, 2)} M7 7v10 M17 9c0 5-10 3-10 8`,
  // two lines meeting into one
  merge: `M6 3v4c0 4 6 5 6 9v5 M18 3v4c0 4-6 5-6 9 M9 18l3 3 3-3`,
  // a four-pointed spark
  ai: 'M12 3l2 6.5 6.5 2.5-6.5 2.5L12 21l-2-6.5L3.5 12 10 9.5z',
  // a flask
  test: 'M9 3h6 M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.4a2 2 0 0 0 1.8-3l-5-9V3 M7 15h10',
  // two sliders
  settings: `M4 7h9 M19 7h1 M4 17h3 M13 17h7 ${ring(16, 7, 2.5)} ${ring(10, 17, 2.5)}`,
  // a folder with an arrow going in: the project window and the [Open project] pin
  project: 'M3 6.5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M12 10.5v5 M9.5 13l2.5 2.5 2.5-2.5',
  // a screen with a prompt: a terminal window and the [Terminal] pin
  terminal: 'M3.5 5h17v14h-17z M7 10l3 2.5L7 15 M12.5 15.5h4.5',
  // a plain window
  window: 'M4 5h16v14H4z M4 9h16',
}

export interface ModelessEntry {
  id: symbol
  title: string
  color: string
  kind?: ModelessKind
  // A short mark (e.g. a document number) that tells apart windows of the same kind on the taskbar.
  badge?: string
  minimized: boolean
  /** Its workspace tab is not the shown one, so neither the window nor its taskbar item is drawn. */
  hidden?: boolean
  restore: () => void
}
export function modelessKindOf(entry: Pick<ModelessEntry, 'kind' | 'color'>): ModelessKind {
  return entry.kind ?? KIND_BY_COLOR[String(entry.color ?? '').trim().toLowerCase()] ?? 'window'
}
/** The number of a document id (`….0012-CH` → `12`), used as the taskbar mark of its window. */
export function documentNumberBadge(docId: string | null | undefined): string | undefined {
  const match = /(\d+)-[A-Za-z]+$/.exec(docId ?? '')
  return match ? String(Number(match[1])) : undefined
}

// Shell instances own registration, including callers with only local minimized state.
const windows = reactive(new Map<symbol, ModelessEntry>())
const bars = reactive(new Map<symbol, number>())
export const modelessWindows = computed(() => [...windows.values()])
export const modelessTaskbarHeight = computed(() => Math.max(0, ...bars.values()))
export function registerModeless(entry: ModelessEntry): void { windows.set(entry.id, entry) }
export function unregisterModeless(id: symbol): void { windows.delete(id) }
export function setModelessTaskbar(id: symbol, height: number): void { bars.set(id, height) }
export function removeModelessTaskbar(id: symbol): void { bars.delete(id) }

export const TASKBAR_STYLE_FIELD = 'designer_taskbar_style'
export const TASKBAR_STYLES = ['flowgate', 'modern', 'dock', 'classic'] as const
export type TaskbarStyle = typeof TASKBAR_STYLES[number]
export function normalizeTaskbarStyle(value: unknown): TaskbarStyle {
  return TASKBAR_STYLES.includes(value as TaskbarStyle) ? value as TaskbarStyle : 'flowgate'
}
export const modelessStyle = ref<TaskbarStyle>('flowgate')
/** False only until the saved style is known (or could not be read in time): nothing is drawn in a style before that. */
export const modelessStyleReady = ref(false)
/** The style to draw in; undefined with no taskbar on screen, or while the saved style is still being read. */
export const drawnModelessStyle = computed(() => (modelessStyleReady.value && modelessTaskbarHeight.value > 0 ? modelessStyle.value : undefined))

// Fixed item widths make overflow independent of title length and language.
// Modern shows every item as a 44px icon tile (menu, designer, separator take about 120px).
// Dock uses the same 44px tiles inside a floating group whose padding and wider separator add about 40px.
// Classic shows names: the menu button and the designer item take about 250px, each window 180px plus a gap.
// Pinned buttons are icon-only in every style (pin = one button plus its gap); with pins a separator follows them.
// Below TASKBAR_COMPACT_WIDTH the [Menu] shows its icon only and the designer item is hidden (compact fixed width).
// FlowGate: a named [Menu] (up to about 105px) with a separator after it, 34px pinned buttons, tabs with an icon and a name, windows 220px, all 2px apart.
// The fixed width holds the Designer's tab; every tab beside it takes `tab`. Where the tabs show icons only
// (`taskbarTabsIconOnly`) every tab, the Designer's too once it has company, takes one icon button.
export const TASKBAR_COMPACT_WIDTH = 640
export const TASKBAR_CLASSIC_TAB_NAMES_WIDTH = 1240
const TAB_ICON = 46
const CAPACITY: Record<TaskbarStyle, [fixed: number, item: number, more: number, pin: number, compact: number, tab: number]> = { flowgate: [300, 222, 76, 36, 80, 140], modern: [120, 48, 52, 48, 80, 48], dock: [160, 48, 52, 48, 110, 48], classic: [250, 186, 80, 42, 90, 140] }
export function taskbarTabsIconOnly(width: number, style: TaskbarStyle): boolean {
  if (style === 'modern' || style === 'dock' || width < TASKBAR_COMPACT_WIDTH) return true
  return style === 'classic' && width <= TASKBAR_CLASSIC_TAB_NAMES_WIDTH
}
/** The width left for the minimized windows beside the [Menu], the pinned buttons and the tabs; below 0 those alone do not fit. */
export function taskbarRoom(width: number, style: TaskbarStyle = 'flowgate', pins = 0, tabs = 1): number {
  const [fixed, , , pin, compact, tab] = CAPACITY[style] ?? CAPACITY.flowgate
  const narrow = width < TASKBAR_COMPACT_WIDTH
  const beside = Math.max(0, tabs - 1)
  const tabRoom = narrow ? (beside ? tabs * TAB_ICON : 0) : beside * (taskbarTabsIconOnly(width, style) ? Math.min(tab, TAB_ICON + 2) : tab)
  return width - (narrow ? compact : fixed) - tabRoom - (pins > 0 ? pins * pin + 16 : 0)
}
export function taskbarCapacity(width: number, count: number, style: TaskbarStyle = 'flowgate', pins = 0, tabs = 1): number {
  const [, item, more] = CAPACITY[style] ?? CAPACITY.flowgate
  const room = Math.max(0, taskbarRoom(width, style, pins, tabs))
  if (count * item <= room) return count
  return Math.max(0, Math.floor((room - more) / item))
}
