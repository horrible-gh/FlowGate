// The Preferences window: one window per page, opened from File › Preferences… and the taskbar
// menu's 「환경설정」 card. Both call `openPreferencesWindow`, so they open the same window; SettingsWindows mounts it.
// The state is core/overlay/settingsWindows.ts's, so the Designer reaches it without this feature.
export { PREFERENCES_TABS, closePreferencesWindow, openPreferencesWindow, preferencesWindowUi } from '@/core/overlay/settingsWindows'
export type { PreferencesTab } from '@/core/overlay/settingsWindows'
