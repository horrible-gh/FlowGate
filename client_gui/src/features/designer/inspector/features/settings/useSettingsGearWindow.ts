import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type ComponentPublicInstance } from 'vue'
import { popupPx, popupZoom, zoomStyle } from '@/core/display/fontScale'

export function useSettingsGearWindow() {
  /** The one ⚙ window open now (its AI role), or null; a card opens with none. */
  const gearOpen = ref<string | null>(null)
  function toggleGear(role: string) {
    if (gearOpen.value === role) return closeGear()
    gearOpen.value = role
  }
  /**
   * (0030-TR 3rd) Closes the ⚙ window by a click (outside it, or on its ⚙), taking what is being typed in it first. The
   * window is dropped before the browser moves the focus for the click, so a box in it would never see its focus leave:
   * the focused box is blurred here, while it is still in the page, which takes its value the way leaving it does
   * ([number][unit] → seconds sent once). Esc does not come here: it closes without taking (a box that holds a typed
   * value keeps that Esc to itself and puts the value back).
   */
  function closeGear() {
    const focused = document.activeElement
    if (focused instanceof HTMLElement && focused.closest('.inspector-ai-pop')) focused.blur()
    gearOpen.value = null
  }
  // (CH QA): only another card or tab closes the window. Each source is compared on its own:
  // a value saved from the window re-reads the Flow and hands down a new target object for the same card, which the
  // former single getter (a new array every time) took for a card change and so closed the window on every pick.
  function onOutside(event: Event) {
    if (gearOpen.value === null) return
    const at = event.target as Element | null
    // 0031-T: the window lives under body now, not in this tab; a press in it (or on a ⚙) is still inside.
    if (at instanceof Node && gearPopNow()?.contains(at)) return
    if (at?.closest?.('.inspector-ai-pop, .inspector-ai-gear')) return
    closeGear()
  }
  function onKey(event: KeyboardEvent) {
    if (event.key === 'Escape') gearOpen.value = null
  }

  /**
   * 0031-T: where the open window goes. It is drawn on the page's top layer (Teleport to body, position: fixed), placed
   * by its row's ⚙: its right edge on the row's right edge (kept GEAR_EDGE inside the browser window), as wide as
   * GEAR_WIDTH (narrower only when the browser window is). Under the row when it fits in the browser window there; else
   * above the row (towards the canvas) when it fits there; only when it fits on neither side does it take the larger side
   * with its height capped (scrolling inside). Placed again when the browser window is resized and when anything around
   * it scrolls (the Inspector body), so it stays by its ⚙. The Inspector's own height no longer matters.
   * 0032-TR: also placed again when what is in the open window changes its height (e.g. the test card's judgement set to
   * '고정' adds the count row), so a grown window turns above / gets capped instead of running off the browser window.
   * The window always stays inside the browser window: when its ⚙ row has been scrolled out of sight it waits at the
   * nearest edge (GEAR_EDGE in) instead of going out with the row.
   */
  const GEAR_GAP = 6
  const GEAR_EDGE = 8
  const GEAR_WIDTH = 360
  const settingsRoot = ref<HTMLElement | null>(null)
  const gearPlace = ref<'below' | 'above'>('below')
  /** The open window's place in the browser window (px), or null while it is first measured (drawn hidden). */
  const gearBox = ref<{ left: number; width: number; top: number | null; bottom: number | null; maxHeight: number | null } | null>(null)
  const gearWidth = ref<number>(GEAR_WIDTH)
  // F160-3: the window carries the Designer's All font size zoom (`popupZoom`); every place and size above is in viewport
  // px (GEAR_WIDTH grows with the zoom) and is divided by that zoom when drawn (`popupPx`).
  const gearStyle = computed(() => {
    const zoom = popupZoom()
    const box = gearBox.value
    if (!box) return { left: '0px', top: '0px', width: popupPx(gearWidth.value, zoom), visibility: 'hidden' as const, ...zoomStyle(zoom) }
    return {
      left: popupPx(box.left, zoom),
      width: popupPx(box.width, zoom),
      top: box.top !== null ? popupPx(box.top, zoom) : undefined,
      bottom: box.bottom !== null ? popupPx(box.bottom, zoom) : undefined,
      maxHeight: box.maxHeight !== null ? popupPx(box.maxHeight, zoom) : undefined,
      ...zoomStyle(zoom),
    }
  })
  /**
   * The drawn window of each role, kept by role: going from one ⚙ to another, the next window may be drawn before the
   * former one is dropped (rows are patched in order), so a single slot would be emptied by the former one.
   */
  const gearPops = new Map<string, HTMLElement>()
  let gearPlacing = 0
  /** 0032-TR: the open window's content height (scrollHeight) at its last placing; a change means its content changed. */
  let gearContent = -1
  /**
   * 0032-TR: watches each drawn window's size. The placing itself (cap on / off) changes only the window's box, not its
   * content height (scrollHeight), so only a content change places it again — no placing loop.
   */
  const gearSizes = typeof ResizeObserver !== 'undefined'
    ? new ResizeObserver(() => {
      const pop = gearPopNow()
      if (pop && pop.scrollHeight !== gearContent) void placeGear()
    })
    : null
  function setGearPop(role: string, element: Element | ComponentPublicInstance | null) {
    const former = gearPops.get(role)
    if (element instanceof HTMLElement) {
      if (former === element) return
      if (former) gearSizes?.unobserve(former)
      gearPops.set(role, element)
      gearSizes?.observe(element)
    } else {
      if (former) gearSizes?.unobserve(former)
      gearPops.delete(role)
    }
  }
  /** The open window's element, or null. */
  function gearPopNow(): HTMLElement | null {
    return gearOpen.value !== null ? gearPops.get(gearOpen.value) ?? null : null
  }
  /** The row line of the open ⚙ (what the window is placed by), or null when it is not in the page. */
  function gearRowOf(role: string): HTMLElement | null {
    const gear = settingsRoot.value?.querySelector<HTMLElement>(`[data-gear="${role}"]`)
    return gear?.closest<HTMLElement>('.inspector-ai-role-line') ?? gear ?? null
  }
  async function placeGear() {
    const turn = ++gearPlacing
    const role = gearOpen.value
    await nextTick()
    const pop = role !== null ? gearPops.get(role) ?? null : null
    const row = role !== null ? gearRowOf(role) : null
    if (turn !== gearPlacing || !pop || !row || gearOpen.value !== role) return
    const viewWidth = window.innerWidth || document.documentElement.clientWidth
    const viewHeight = window.innerHeight || document.documentElement.clientHeight
    const at = row.getBoundingClientRect()
    const zoom = popupZoom()
    const width = Math.max(0, Math.min(GEAR_WIDTH * zoom, viewWidth - 2 * GEAR_EDGE))
    const left = Math.max(GEAR_EDGE, Math.min(at.right, viewWidth - GEAR_EDGE) - width)
    // measured at its own height first: no cap, at its final width (a label may wrap), so the window can be seen whole
    if (gearBox.value) gearBox.value = { ...gearBox.value, left, width, maxHeight: null }
    else gearWidth.value = width
    await nextTick()
    if (turn !== gearPlacing || gearPopNow() !== pop) return
    // its drawn height in viewport px (offsetHeight is in its own, unzoomed px)
    const full = zoom === 1 ? pop.offsetHeight : pop.getBoundingClientRect().height
    gearContent = pop.scrollHeight
    // 0032-TR: the edges the window grows from, kept inside the browser window (a row scrolled out of sight above or
    // below no longer puts the window, or the room it counts, outside it)
    const inView = (y: number) => Math.max(GEAR_EDGE, Math.min(viewHeight - GEAR_EDGE, y))
    const downFrom = inView(at.bottom + GEAR_GAP)
    const upFrom = inView(at.top - GEAR_GAP)
    const below = viewHeight - GEAR_EDGE - downFrom
    const above = upFrom - GEAR_EDGE
    const up = full > below && (full <= above || above > below)
    const room = Math.floor(up ? above : below)
    gearPlace.value = up ? 'above' : 'below'
    gearBox.value = {
      left,
      width,
      top: up ? null : Math.round(downFrom),
      bottom: up ? Math.round(viewHeight - upFrom) : null,
      maxHeight: full > room ? Math.max(0, room) : null,
    }
  }
  // a newly opened window starts hidden and unplaced (set before it is drawn, so it never shows at a former place)
  watch(gearOpen, () => {
    gearContent = -1
    gearBox.value = null
    gearPlace.value = 'below'
    gearWidth.value = GEAR_WIDTH
  }, { flush: 'sync' })
  watch(gearOpen, (role) => { if (role !== null) void placeGear() }, { flush: 'post' })
  function onResize() {
    if (gearOpen.value !== null) void placeGear()
  }
  /** Something scrolled (the Inspector body, the page): the window follows its ⚙. Its own inner scroll is not a move. */
  function onScroll(event: Event) {
    if (gearOpen.value === null) return
    if (event.target instanceof Node && gearPopNow()?.contains(event.target)) return
    void placeGear()
  }
  onMounted(() => {
    document.addEventListener('pointerdown', onOutside, true)
    document.addEventListener('keydown', onKey)
    document.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onResize)
  })
  onBeforeUnmount(() => {
    document.removeEventListener('pointerdown', onOutside, true)
    document.removeEventListener('keydown', onKey)
    document.removeEventListener('scroll', onScroll, true)
    window.removeEventListener('resize', onResize)
    gearSizes?.disconnect()
  })

  return { gearOpen, toggleGear, closeGear, settingsRoot, gearPlace, gearStyle, setGearPop }
}
