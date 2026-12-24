// Flow Tabs strip: the strip never shows a scrollbar (it used to take its height out of the 36px and squash the tabs).
// The wheel scrolls it sideways, and only while the tabs overflow a list button (VS Code style) sits at the right end,
// outside the tablist: it opens every open Flow in tab order (ui/Dropdown); picking one activates it. A tab hidden by
// the overflow that holds an ended run / chat mark, a merge conflict or a Git run puts a dot on the list button.
import { nextTick, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import type { FlowTabConflict } from './flowTabConflicts'
import type { GitTabActivity } from './gitTabActivity'

export interface FlowTabOverflowOptions {
  readonly props: {
    readonly tabs: readonly { readonly flowId: string; readonly name: string }[]
    readonly activeFlowId: string | null
    readonly runStates?: unknown
    readonly chatStates?: unknown
    readonly archived?: unknown
    readonly runEnds?: unknown
    readonly chatEnds?: unknown
    readonly conflicts?: unknown
    readonly terminalStates?: unknown
    readonly gitActivity?: unknown
    readonly subflow?: { readonly title: string } | null
  }
  readonly stripRef: Ref<HTMLElement | null>
  readonly tabRefs: Map<string, HTMLElement>
  /** The flowIds of the tabs folded to their number (a fold changes the content width). */
  readonly compactIds: Ref<string[]>
  conflictOf(flowId: string): FlowTabConflict | null
  hasEndMark(flowId: string): boolean
  gitOf(flowId: string): GitTabActivity | null
  revealTab(flowId: string | null): void
  focusTab(flowId: string): void
  activate(flowId: string): void
}

export function useFlowTabOverflow(options: FlowTabOverflowOptions) {
  const { props, stripRef, tabRefs, compactIds, conflictOf, hasEndMark, gitOf, revealTab, focusTab } = options

  const barRef = ref<HTMLElement | null>(null)
  const listRef = ref<{ close: () => void; isOpen: boolean } | null>(null)
  const listItemsRef = ref<HTMLElement | null>(null)
  /** The tabs do not fit: the list button shows. Measured against the whole bar (not the strip, which the button itself
   *  narrows), so the button never keeps itself shown once the tabs would fit without it. */
  const overflowing = ref(false)
  /** a tab scrolled out of the strip's view holds something to look at: an ended run / chat mark, a merge conflict
   *  (merge conflict) or a conflict an AI is resolving (AI resolving). */
  const hiddenMark = ref(false)
  let resizeObserver: ResizeObserver | null = null

  function updateOverflow() {
    const strip = stripRef.value
    const bar = barRef.value
    if (!strip || !bar) return
    overflowing.value = strip.scrollWidth - bar.clientWidth > 1
    updateHiddenMark()
  }

  function updateHiddenMark() {
    const strip = stripRef.value
    if (!strip || !overflowing.value) {
      hiddenMark.value = false
      return
    }
    const view = strip.getBoundingClientRect()
    hiddenMark.value = props.tabs.some((tab) => {
      if (!conflictOf(tab.flowId) && !hasEndMark(tab.flowId) && !gitOf(tab.flowId)) return false
      const rect = tabRefs.get(tab.flowId)?.getBoundingClientRect()
      return !!rect && (rect.left < view.left - 1 || rect.right > view.right + 1)
    })
  }

  onMounted(() => {
    updateOverflow()
    if (typeof ResizeObserver === 'function') {
      resizeObserver = new ResizeObserver(() => updateOverflow())
      if (barRef.value) resizeObserver.observe(barRef.value)
    }
  })

  // Tabs opened / closed / renamed, a run / chat mark or an open subflow's name that widens a tab, change the content width.
  watch(
    () => [props.tabs.map((tab) => `${tab.flowId}\t${tab.name}`).join('\n'), JSON.stringify(props.runStates ?? {}),
      JSON.stringify(props.chatStates ?? {}), JSON.stringify(props.archived ?? {}), JSON.stringify(props.runEnds ?? {}),
      JSON.stringify(props.chatEnds ?? {}), JSON.stringify(props.conflicts ?? {}), JSON.stringify(props.terminalStates ?? {}), JSON.stringify(props.gitActivity ?? {}), props.activeFlowId, props.subflow?.title, compactIds.value.join('\n')],
    () => nextTick(updateOverflow),
  )

  // The button narrows the strip when it appears: keep the active tab in view.
  watch(overflowing, () => revealTab(props.activeFlowId))

  /** A vertical wheel scrolls the strip sideways while the tabs overflow (there is no scrollbar to grab). */
  function onWheel(event: WheelEvent) {
    const strip = stripRef.value
    if (!strip || !overflowing.value) return
    const delta = Math.abs(event.deltaY) > Math.abs(event.deltaX) ? event.deltaY : event.deltaX
    if (delta === 0) return
    event.preventDefault()
    strip.scrollLeft += event.deltaMode === 1 ? delta * 16 : event.deltaMode === 2 ? delta * strip.clientWidth : delta
  }

  function listItems(): HTMLElement[] {
    return [...(listItemsRef.value?.querySelectorAll<HTMLElement>('[data-test="designer-flow-tab-list-item"]') ?? [])]
  }

  // The list opens on the active Flow: focus it and scroll it into the list's view (the menu focuses its first item).
  watch(
    () => listRef.value?.isOpen === true,
    (open) => {
      if (!open) return
      nextTick(() => {
        const items = listItems()
        const active = items.find((item) => item.dataset.flowId === props.activeFlowId) ?? items[0]
        active?.focus()
        active?.scrollIntoView?.({ block: 'nearest' })
      })
    },
    { flush: 'post' },
  )

  function onListKeydown(event: KeyboardEvent) {
    const items = listItems()
    if (items.length === 0) return
    const at = items.indexOf(document.activeElement as HTMLElement)
    let next = -1
    if (event.key === 'ArrowDown') next = at < 0 ? 0 : (at + 1) % items.length
    else if (event.key === 'ArrowUp') next = at < 0 ? items.length - 1 : (at - 1 + items.length) % items.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = items.length - 1
    if (next === -1) return
    event.preventDefault()
    items[next].focus()
    items[next].scrollIntoView?.({ block: 'nearest' })
  }

  function pickFromList(flowId: string, close: () => void) {
    close()
    if (flowId !== props.activeFlowId) options.activate(flowId)
    else revealTab(flowId)
    focusTab(flowId)
  }

  onBeforeUnmount(() => {
    resizeObserver?.disconnect()
    resizeObserver = null
  })

  return { barRef, listRef, listItemsRef, overflowing, hiddenMark, updateOverflow, onWheel, onListKeydown, pickFromList }
}
