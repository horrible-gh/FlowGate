import { computed, reactive, ref } from 'vue'

// What a window is about. The taskbar draws one line icon per kind so icon-only styles (modern, dock) can tell
// windows apart; a window that names no kind gets one from its kind colour, and 'window' when that is unknown too.
export const MODELESS_KINDS = ['document', 'history', 'change', 'note', 'question', 'git', 'merge', 'ai', 'test', 'settings', 'project', 'terminal', 'window'] as const
export type ModelessKind = typeof MODELESS_KINDS[number]
const KIND_BY_COLOR: Record<string, ModelessKind> = { '#4ba3ff': 'document', '#8b9bb2': 'history', '#52b788': 'git', '#a78bfa': 'ai', '#f0a23a': 'test', '#94a3b8': 'settings' }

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

// Fixed item widths make overflow independent of title length and language.
// Modern shows every item as a 44px icon tile (menu, designer, separator take about 120px).
// Dock uses the same 44px tiles inside a floating group whose padding and wider separator add about 40px.
// Classic shows names: the menu button and the designer item take about 250px, each window 180px plus a gap.
// Pinned buttons are icon-only in every style (pin = one button plus its gap); with pins a separator follows them.
// Below TASKBAR_COMPACT_WIDTH the [Menu] shows its icon only and the designer item is hidden (compact fixed width).
// The fixed width holds the Designer's tab; every tab beside it takes `tab`. Where the tabs show icons only
// (`taskbarTabsIconOnly`) every tab, the Designer's too once it has company, takes one icon button.
export const TASKBAR_COMPACT_WIDTH = 640
export const TASKBAR_CLASSIC_TAB_NAMES_WIDTH = 1240
const TAB_ICON = 46
const CAPACITY: Record<TaskbarStyle, [fixed: number, item: number, more: number, pin: number, compact: number, tab: number]> = { flowgate: [260, 226, 80, 46, 90, 130], modern: [120, 48, 52, 48, 80, 48], dock: [160, 48, 52, 48, 110, 48], classic: [250, 186, 80, 42, 90, 140] }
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
