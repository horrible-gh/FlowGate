import { reactive } from 'vue'

export type CardManageTab = 'run' | 'counts'

// The Designer shell mounts one 「내 카드 관리」 window shared by the taskbar and the Inspector.
export const cardManageWindowUi = reactive({
  open: false,
  minimized: false,
  tab: 'run' as CardManageTab,
  /** Bumped when an open window is asked for again: the window comes to the front. */
  raise: 0,
})

/** Opens the window on `tab`; an open or minimized window switches to it and comes back to the front instead of a second one. */
export function openCardManageWindow(tab: CardManageTab = 'run'): void {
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
