import { onBeforeUnmount, watch } from 'vue'
import { useMobileContext } from '../../mobileContext'

/**
 * While the calling More screen is in sight, `<html data-more-windows>` is set: on a phone moreManage.css then draws
 * the windows opened from it over the whole screen. `--more-window-top` / `--more-window-height` follow the visible part
 * of the screen, so the on-screen keyboard never covers a window's buttons.
 */
export function useMoreWindows(): void {
  const ctx = useMobileContext()
  const root = document.documentElement
  const viewport = window.visualViewport
  let shown = false

  function fit(): void {
    if (!viewport) return
    root.style.setProperty('--more-window-top', `${viewport.offsetTop}px`)
    root.style.setProperty('--more-window-height', `${viewport.height}px`)
  }

  function show(on: boolean): void {
    if (on === shown) return
    shown = on
    if (on) {
      root.dataset.moreWindows = ''
      fit()
      viewport?.addEventListener('resize', fit)
      viewport?.addEventListener('scroll', fit)
      return
    }
    delete root.dataset.moreWindows
    root.style.removeProperty('--more-window-top')
    root.style.removeProperty('--more-window-height')
    viewport?.removeEventListener('resize', fit)
    viewport?.removeEventListener('scroll', fit)
  }

  // The More tab stays mounted behind the other tabs.
  watch(() => ctx.state.tab === 'more', show, { immediate: true })
  onBeforeUnmount(() => show(false))
}
