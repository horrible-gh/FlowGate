// Flow Tabs strip: a tab dragged sideways (primary pointer, past a few px — a shorter press stays a click; the close
// button never starts a drag) raises `reorder` (its final index); a drop line shows where it lands; held near the
// strip's ends it keeps scrolling the strip (a requestAnimationFrame loop) until moved away.
import { computed, onBeforeUnmount, reactive, watch, type Ref } from 'vue'

export interface FlowTabDragOptions {
  tabs(): readonly { readonly flowId: string }[]
  readonly stripRef: Ref<HTMLElement | null>
  readonly tabRefs: Map<string, HTMLElement>
  reorder(flowId: string, toIndex: number): void
}

export function useFlowTabDrag(options: FlowTabDragOptions) {
  const { stripRef, tabRefs } = options

  /** A press moving less than this stays a click. */
  const DRAG_THRESHOLD = 4
  /** Near the strip's ends (within this many px, or past them) a drag keeps scrolling the strip while the pointer rests
   *  there — one requestAnimationFrame loop, not one step per pointermove — faster the closer it is to the end. */
  const EDGE_ZONE = 32
  /** Edge scroll speed in px/s: at the zone's inner border, and at (or past) the strip's end. */
  const EDGE_SPEED_MIN = 120
  const EDGE_SPEED_MAX = 900
  /** A longer gap between frames (slow frame, hidden page) scrolls only this many ms' worth. */
  const EDGE_FRAME_MAX_MS = 50

  const drag = reactive({ flowId: null as string | null, pointerId: -1, startX: 0, active: false, toIndex: -1 })
  let suppressClick = false
  let suppressTimer: ReturnType<typeof setTimeout> | null = null
  /** The dragging pointer's last clientX; the edge loop reads it between pointermoves. */
  let pointerX = 0
  let edgeFrame: number | null = null
  let edgeLastTime: number | null = null
  /** Sub-pixel scroll not applied yet (scrollLeft may round small steps away on high refresh rates). */
  let edgeCarry = 0

  /** Where the dragged tab would land: a line before / after one of the other tabs; null while it would not move. */
  const dropMark = computed<{ flowId: string; side: 'before' | 'after' } | null>(() => {
    if (!drag.active || drag.flowId === null) return null
    const from = options.tabs().findIndex((tab) => tab.flowId === drag.flowId)
    if (from === -1 || drag.toIndex === -1 || drag.toIndex === from) return null
    const others = options.tabs().filter((tab) => tab.flowId !== drag.flowId)
    if (others.length === 0) return null
    return drag.toIndex < others.length
      ? { flowId: others[drag.toIndex].flowId, side: 'before' }
      : { flowId: others[others.length - 1].flowId, side: 'after' }
  })

  function onPointerDown(event: PointerEvent, flowId: string) {
    if (event.button !== 0 || !event.isPrimary || drag.flowId !== null) return
    // The close button closes; it never starts a drag.
    if ((event.target as Element | null)?.closest?.('.flow-tab-close')) return
    drag.flowId = flowId
    drag.pointerId = event.pointerId
    drag.startX = event.clientX
    drag.active = false
    drag.toIndex = -1
    document.addEventListener('pointermove', onPointerMove)
    document.addEventListener('pointerup', onPointerUp)
    document.addEventListener('pointercancel', onPointerCancel)
  }

  /** The final index of the dragged tab for a pointer at `x`: the number of other tabs whose middle lies left of it. */
  function dropIndexAt(x: number): number {
    let index = 0
    for (const tab of options.tabs()) {
      if (tab.flowId === drag.flowId) continue
      const rect = tabRefs.get(tab.flowId)?.getBoundingClientRect()
      if (rect && x > rect.left + rect.width / 2) index += 1
    }
    return index
  }

  /** Signed edge scroll speed (px/s) for a pointer at `x`: < 0 near the left end, > 0 near the right end, 0 elsewhere or
   *  when the strip cannot scroll further that way. */
  function edgeSpeedAt(x: number): number {
    const strip = stripRef.value
    if (!strip) return 0
    const rect = strip.getBoundingClientRect()
    const zone = Math.min(EDGE_ZONE, rect.width / 3)
    if (zone <= 0) return 0
    const speed = (depth: number) => EDGE_SPEED_MIN + (EDGE_SPEED_MAX - EDGE_SPEED_MIN) * Math.min(1, depth / zone)
    const maxScroll = strip.scrollWidth - strip.clientWidth
    if (x < rect.left + zone && strip.scrollLeft > 0.5) return -speed(rect.left + zone - x)
    if (x > rect.right - zone && strip.scrollLeft < maxScroll - 0.5) return speed(x - (rect.right - zone))
    return 0
  }

  function edgeTick(time: number) {
    edgeFrame = null
    const strip = stripRef.value
    const speed = drag.active ? edgeSpeedAt(pointerX) : 0
    if (!strip || speed === 0) {
      stopEdgeScroll()
      return
    }
    if (edgeLastTime !== null) {
      edgeCarry += (speed * Math.min(EDGE_FRAME_MAX_MS, Math.max(0, time - edgeLastTime))) / 1000
      const step = Math.trunc(edgeCarry)
      if (step !== 0) {
        edgeCarry -= step
        strip.scrollLeft += step
        // The tabs moved under a resting pointer, so the landing place moves too.
        drag.toIndex = dropIndexAt(pointerX)
      }
    }
    edgeLastTime = time
    edgeFrame = requestAnimationFrame(edgeTick)
  }

  /** Starts the edge loop when the pointer is in an edge zone; a running loop stops by itself once it leaves. */
  function updateEdgeScroll() {
    if (edgeFrame !== null || typeof requestAnimationFrame !== 'function') return
    if (edgeSpeedAt(pointerX) === 0) return
    edgeLastTime = null
    edgeCarry = 0
    edgeFrame = requestAnimationFrame(edgeTick)
  }

  function stopEdgeScroll() {
    if (edgeFrame !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(edgeFrame)
    edgeFrame = null
    edgeLastTime = null
    edgeCarry = 0
  }

  function onPointerMove(event: PointerEvent) {
    if (drag.flowId === null || event.pointerId !== drag.pointerId) return
    if (!drag.active) {
      if (Math.abs(event.clientX - drag.startX) < DRAG_THRESHOLD) return
      drag.active = true
    }
    event.preventDefault()
    pointerX = event.clientX
    drag.toIndex = dropIndexAt(pointerX)
    updateEdgeScroll()
  }

  function onPointerUp(event: PointerEvent) {
    if (drag.flowId === null || event.pointerId !== drag.pointerId) return
    const { flowId, active, toIndex } = drag
    endDrag()
    if (!active) return
    // The release ends a drag, not a click on the tab under it.
    suppressClick = true
    if (suppressTimer !== null) clearTimeout(suppressTimer)
    suppressTimer = setTimeout(() => { suppressClick = false; suppressTimer = null }, 0)
    const from = options.tabs().findIndex((tab) => tab.flowId === flowId)
    if (flowId !== null && from !== -1 && toIndex !== -1 && toIndex !== from) options.reorder(flowId, toIndex)
  }

  function onPointerCancel(event: PointerEvent) {
    if (event.pointerId === drag.pointerId) endDrag()
  }

  function endDrag() {
    stopEdgeScroll()
    drag.flowId = null
    drag.pointerId = -1
    drag.active = false
    drag.toIndex = -1
    document.removeEventListener('pointermove', onPointerMove)
    document.removeEventListener('pointerup', onPointerUp)
    document.removeEventListener('pointercancel', onPointerCancel)
  }

  // A tab closed while it is being dragged ends the drag.
  watch(
    () => options.tabs().map((tab) => tab.flowId).join('\n'),
    () => {
      if (drag.flowId !== null && !options.tabs().some((tab) => tab.flowId === drag.flowId)) endDrag()
    },
  )

  onBeforeUnmount(() => {
    endDrag()
    if (suppressTimer !== null) clearTimeout(suppressTimer)
  })

  return {
    drag,
    dropMark,
    onPointerDown,
    /** The release of a drag just ended: it is not a click on the tab under it. */
    clickSuppressed: () => suppressClick,
  }
}
