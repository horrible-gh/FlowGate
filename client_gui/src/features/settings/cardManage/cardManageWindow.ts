import { reactive } from 'vue'

// The 「내 카드 관리」 window: the taskbar menu's 「실행 시간」 card and the card settings' 「⚙ 기본값 바꾸기」 open it; the Designer Shell mounts it.
export const cardManageWindowUi = reactive({
  open: false,
  minimized: false,
  /** Bumped when an open window is asked for again: the window comes to the front. */
  raise: 0,
})

/** Opens the window; an open or minimized window comes back to the front instead of a second one. */
export function openCardManageWindow(): void {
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
