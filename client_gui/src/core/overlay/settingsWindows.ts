import { reactive } from 'vue'

export const PREFERENCES_TABS = ['font', 'tabs', 'density'] as const
export type PreferencesTab = (typeof PREFERENCES_TABS)[number]
export type CardManageTab = 'basic' | 'work' | 'test'
export const ME_WINDOW_KEYS = ['theme', 'agents', 'account', 'security'] as const
export type MeWindowKey = (typeof ME_WINDOW_KEYS)[number]

export const preferencesWindowUi = reactive({
  open: false,
  minimized: false,
  tab: 'font' as PreferencesTab,
  /** Bumped when an open window is asked for again: the window comes to the front. */
  raise: 0,
})

export const cardManageWindowUi = reactive({
  open: false,
  minimized: false,
  tab: 'basic' as CardManageTab,
  /** Bumped when an open window is asked for again: the window comes to the front. */
  raise: 0,
  flowId: null as string | null,
})

export const meWindowsUi = reactive(Object.fromEntries(ME_WINDOW_KEYS.map((key) => [key, { open: false, minimized: false, raise: 0 }])) as
  Record<MeWindowKey, { open: boolean; minimized: boolean; raise: number }>)

/** Opens the window (on `tab` when given); an open or minimized window comes back to the front instead of a second one. */
export function openPreferencesWindow(tab?: PreferencesTab): void {
  if (tab) preferencesWindowUi.tab = tab
  preferencesWindowUi.minimized = false
  if (!preferencesWindowUi.open) {
    preferencesWindowUi.open = true
    return
  }
  preferencesWindowUi.raise += 1
}

export function closePreferencesWindow(): void {
  preferencesWindowUi.open = false
  preferencesWindowUi.minimized = false
}

/** Opens the window on `tab`; an open or minimized window switches to it and comes back to the front instead of a second one. */
export function openCardManageWindow(tab: CardManageTab = 'basic'): void {
  cardManageWindowUi.tab = tab
  cardManageWindowUi.minimized = false
  if (!cardManageWindowUi.open) {
    cardManageWindowUi.open = true
    return
  }
  cardManageWindowUi.raise += 1
}

export function closeCardManageWindow(): void {
  cardManageWindowUi.open = false
  cardManageWindowUi.minimized = false
}

export function setCardManageFlow(flowId: string | null): void {
  cardManageWindowUi.flowId = flowId
}

export function openMeWindow(key: MeWindowKey): void {
  const win = meWindowsUi[key]
  if (!win.open) {
    win.open = true
    return
  }
  win.minimized = false
  win.raise += 1
}

export function closeMeWindow(key: MeWindowKey): void {
  meWindowsUi[key].open = false
}

export function closeSettingsWindows(): void {
  closePreferencesWindow()
  closeCardManageWindow()
  for (const key of ME_WINDOW_KEYS) {
    meWindowsUi[key].open = false
    meWindowsUi[key].minimized = false
  }
  cardManageWindowUi.flowId = null
}
