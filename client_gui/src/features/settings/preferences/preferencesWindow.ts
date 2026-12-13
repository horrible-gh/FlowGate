import { reactive } from 'vue'

// The Preferences window (F160-1 R §2): one window per page, opened from File › Preferences… and (F160-4) the taskbar
// menu's 「환경설정」 card. Both call `openPreferencesWindow`, so they open the same window; the Designer Shell mounts it.
// Plain state, so a caller needs no store and no reference to the Shell.

export const PREFERENCES_TABS = ['font', 'tabs', 'density'] as const
export type PreferencesTab = (typeof PREFERENCES_TABS)[number]

export const preferencesWindowUi = reactive({
  open: false,
  minimized: false,
  tab: 'font' as PreferencesTab,
  /** Bumped when an open window is asked for again: the window comes to the front. */
  raise: 0,
})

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
