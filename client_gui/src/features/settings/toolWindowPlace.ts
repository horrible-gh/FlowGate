// Place and size of the windows of the Tool installation screen (logins, installation guide). A window opens right under
// the row of its tool, at the row's right edge, and is as high as its content. A moved window stays where the person put
// it, a resized one keeps its size. It never sticks out of the screen. On a phone and in a narrow window it fills the
// screen.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type ModelessShell from '@/components/ui/ModelessShell.vue'
import { useDevice } from '@/core/device'
import { popupZoom } from '@/core/display/fontScale'
import { modelessTaskbarHeight } from '@/core/overlay/modelessRegistry'
import type { ToolName } from './systemToolsApi'

export type ToolWindowShell = InstanceType<typeof ModelessShell>

const UNDER_ROW = 10
/** Kept free between a window and the edge of the screen. */
const EDGE = 8
/** Up to this width the screen has its phone layout, and a window fills it. */
const NARROW = 560

interface Spot {
  x: number
  y: number
  /** What was last given to the shell; anything else there is the work of the person. */
  given: ReturnType<ToolWindowShell['geometry']>
  resized: boolean
}

const within = (value: number, room: number) => Math.max(EDGE, Math.min(value, room - EDGE))

/** Call it in the setup of the component that shows the windows; `width` is the one they open with. */
export function useToolWindowPlace(width: number) {
  const { detected } = useDevice()
  const screenWidth = ref(window.innerWidth)
  // The shell fills the screen by itself only in the mobile view, but the Tool installation screen is part of the PC view.
  const fillsScreen = computed(() => screenWidth.value <= NARROW || detected.value.startsWith('phone'))

  const shells: Partial<Record<ToolName, ToolWindowShell | null>> = {}
  const contents: Partial<Record<ToolName, HTMLElement | null>> = {}
  const spots: Partial<Record<ToolName, Spot>> = {}
  const fitAll = () => (Object.keys(contents) as ToolName[]).forEach(fit)
  const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(fitAll)

  function setShell(tool: ToolName, shell: ToolWindowShell | null): void {
    shells[tool] = shell
  }

  /** Another element is a window that was opened anew. */
  function setContent(tool: ToolName, el: HTMLElement | null): void {
    const before = contents[tool]
    if (el === before) return
    if (before) observer?.unobserve(before)
    contents[tool] = el
    delete spots[tool]
    if (!el) return
    observer?.observe(el)
    void nextTick(() => fit(tool))
  }

  function openSpot(tool: ToolName, shell: ToolWindowShell): Spot {
    const row = document.querySelector(`[data-panel="system-tools"] [data-tool="${tool}"]`)?.getBoundingClientRect()
    const x = (row?.right ?? window.innerWidth - EDGE) - width
    const y = (row?.bottom ?? 0) + UNDER_ROW
    // The height follows from the content once that has the width of the window.
    shell.setGeometry({ x, y, width, height: shell.geometry().height })
    void nextTick(() => fit(tool))
    return { x, y, given: shell.geometry(), resized: false }
  }

  function fit(tool: ToolName): void {
    const shell = shells[tool]
    const content = contents[tool]
    const body = content?.parentElement
    const panel = content?.closest('.ui-modeless-panel')
    // Without a height the window is minimized.
    if (!shell || !content || !body || !panel || fillsScreen.value || content.offsetHeight === 0) return
    const spot = spots[tool]
    if (!spot) {
      spots[tool] = openSpot(tool, shell)
      return
    }
    const now = shell.geometry()
    if (now.x !== spot.given.x || now.y !== spot.given.y) Object.assign(spot, { x: now.x, y: now.y })
    if (now.width !== spot.given.width || now.height !== spot.given.height) spot.resized = true
    const { paddingTop, paddingBottom } = window.getComputedStyle(body)
    const padding = ((parseFloat(paddingTop) || 0) + (parseFloat(paddingBottom) || 0)) * popupZoom()
    const frame = panel.getBoundingClientRect().height - body.getBoundingClientRect().height
    const room = window.innerHeight - modelessTaskbarHeight.value
    const height = spot.resized ? now.height : Math.min(room - 2 * EDGE, Math.ceil(frame + padding + content.getBoundingClientRect().height))
    shell.setGeometry({ x: within(spot.x, window.innerWidth - now.width), y: within(spot.y, room - height), width: now.width, height })
    spot.given = shell.geometry()
  }

  const refit = () => { void nextTick(fitAll) }
  watch([modelessTaskbarHeight, popupZoom], refit)

  function onScreenResize(): void {
    screenWidth.value = window.innerWidth
    refit()
  }
  window.addEventListener('resize', onScreenResize)

  onBeforeUnmount(() => {
    window.removeEventListener('resize', onScreenResize)
    observer?.disconnect()
  })

  return { fillsScreen, setShell, setContent, bringToFront: (tool: ToolName) => shells[tool]?.bringToFront() }
}
