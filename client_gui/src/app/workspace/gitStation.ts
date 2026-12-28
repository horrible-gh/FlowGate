// Where the workspace shows the Git station: in a small window over the Designer or in the Git tab, never in both. What is
// picked in it and the base chosen on its bar go along from one to the other. It follows the project the Designer shows
// until another one is chosen in the station; that choice never changes what the Designer shows.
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
  /** The project the station shows. */
  readonly projectId: Readonly<Ref<string | null>>
  /** Shows another project in the station, up to its closing or another project in the Designer. */
  choose: (projectId: string) => void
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
  /** Null while the station follows the Designer. */
  const chosen = ref<string | null>(null)
  const projectId = computed(() => (designerTaskbarPort.projectId === null ? null : chosen.value ?? designerTaskbarPort.projectId))
  const tabOpen = computed(() => workspace.tabs.value.some((tab) => tab.key === GIT_TAB))
  let moving = false

  function forget(): void {
    pick.value = null
    base.value = null
  }

  function choose(id: string): void {
    if (id === projectId.value) return
    chosen.value = id === designerTaskbarPort.projectId ? null : id
    forget()
  }

  // The tab may also be opened by an address, Back or the menu.
  watch(tabOpen, (open) => {
    if (open) windowOpen.value = false
    else if (!moving) { chosen.value = null; forget() }
  }, { flush: 'sync' })

  function closeWindow(): void {
    windowOpen.value = false
    chosen.value = null
    forget()
  }
  watch(() => designerTaskbarPort.projectId, (now) => {
    // The Designer went to the project the station already shows (a Flow opened from it): nothing changes here.
    if (now !== null && chosen.value === now) chosen.value = null
    else closeWindow()
  }, { flush: 'sync' })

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

  return { windowOpen, projectId, choose, pick, base, open, closeWindow, toWindow }
}
