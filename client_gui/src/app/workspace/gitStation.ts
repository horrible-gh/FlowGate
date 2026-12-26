// Where the workspace shows the Git station: in a small window over the Designer or in the Git tab, never in both. What is
// picked in it and the base chosen on its bar go along from one to the other. It follows the project the Designer shows.
import { computed, ref, shallowRef, watch, type Ref, type ShallowRef } from 'vue'
import { DESIGNER_PANE } from '@/core/overlay/panes'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import type { StationPick } from '@/features/git'
import type { Workspace } from './workspace'

export const GIT_TAB = 'git'

/** The open conflicts the Git tab has read last: the number on the tab. */
export const stationConflicts = ref(0)

export interface GitStationPlace {
  readonly windowOpen: Readonly<Ref<boolean>>
  readonly pick: ShallowRef<StationPick | null>
  /** The base chosen on the bar; null for the first one of the server. */
  readonly base: Ref<string | null>
  /** Shows the tab if there is one, else opens the window; answers whether the station is in the window. */
  open: () => Promise<boolean>
  closeWindow: () => void
  /** From the tab into the window. */
  toWindow: () => Promise<void>
}

/** Belongs to the calling component (the workspace frame). */
export function useGitStation(workspace: Workspace): GitStationPlace {
  const windowOpen = ref(false)
  const pick = shallowRef<StationPick | null>(null)
  const base = ref<string | null>(null)
  const tabOpen = computed(() => workspace.tabs.value.some((tab) => tab.key === GIT_TAB))
  let moving = false

  function forget(): void {
    pick.value = null
    base.value = null
  }

  // The tab may also be opened by an address, Back or the menu.
  watch(tabOpen, (open) => {
    if (open) windowOpen.value = false
    else if (!moving) forget()
  }, { flush: 'sync' })

  function closeWindow(): void {
    windowOpen.value = false
    forget()
  }
  watch(() => designerTaskbarPort.projectId, closeWindow, { flush: 'sync' })

  async function open(): Promise<boolean> {
    if (tabOpen.value) { await workspace.openTab(GIT_TAB); return false }
    windowOpen.value = designerTaskbarPort.projectId !== null
    return windowOpen.value
  }

  async function toWindow(): Promise<void> {
    if (moving || !(await workspace.openTab(DESIGNER_PANE))) return
    moving = true
    try {
      if (await workspace.closeTab(GIT_TAB)) windowOpen.value = designerTaskbarPort.projectId !== null
    } finally { moving = false }
  }

  return { windowOpen, pick, base, open, closeWindow, toWindow }
}
