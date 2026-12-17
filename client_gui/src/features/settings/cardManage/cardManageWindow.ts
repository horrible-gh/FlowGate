// SettingsWindows mounts one 「내 카드 관리」 window for the taskbar tabs and the 「기본값 바꾸기」 shortcut.
// The state is core/overlay/settingsWindows.ts's, so the Designer reaches it without this feature.
export { cardManageWindowUi, closeCardManageWindow, openCardManageWindow } from '@/core/overlay/settingsWindows'
export type { CardManageTab } from '@/core/overlay/settingsWindows'
