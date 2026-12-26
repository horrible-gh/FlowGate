// The workspace: the Designer and the other tab screens, open side by side with one of them shown (WorkspaceFrame draws
// them). The address bar follows the shown tab, so the router stays the only way a tab is shown: a move to a tab's
// address shows that tab, Back and Forward go through the tabs, and any other address ends the workspace. Opening the
// Designer starts it; the same screens reached from the dashboard keep the App chrome.
//
// Each tab keeps its own route (`WorkspaceTab.route`), which is what its screen sees, so a tab in the background does not
// follow another tab's address.
import { computed, nextTick, ref, shallowRef, type ComputedRef, type Ref, type ShallowRef } from 'vue'
import {
  loadRouteLocation, START_LOCATION,
  type RouteLocationNormalized, type RouteLocationNormalizedLoaded, type RouteLocationRaw, type Router,
} from 'vue-router'
import { useDevice } from '@/core/device'
import { askPane, DESIGNER_PANE, paneHolds, setPanes, setPaneStaysRule } from '@/core/overlay/panes'
import { readWorkspaceSession, saveWorkspaceSession } from './session'
import { isTabKey, tabDef, WORKSPACE_TABS, type WorkspaceTabKey } from './tabs'

export interface WorkspaceTab {
  readonly key: WorkspaceTabKey
  /** The tab's current address. */
  readonly route: ShallowRef<RouteLocationNormalizedLoaded>
}

export interface Workspace {
  readonly active: ComputedRef<boolean>
  readonly current: Readonly<Ref<WorkspaceTabKey>>
  /** In opening order; the Designer is always the first. */
  readonly tabs: Readonly<ShallowRef<readonly WorkspaceTab[]>>
  /** Shows a tab (opening it if needed) and answers whether it is the shown one now. */
  openTab: (key: WorkspaceTabKey) => Promise<boolean>
  /** Closes a tab; the shown one gives way to the tab right before it. Answers whether it is closed. */
  closeTab: (key: WorkspaceTabKey) => Promise<boolean>
  /**
   * Asks about the unsaved edits of every tab, each on its own screen, before something the router does not see (the
   * mobile screen) replaces the workspace. `false`: the person stays on the tab that asked.
   */
  canLeave: () => Promise<boolean>
  /** Moves a tab that is not shown, leaving the address bar alone. */
  moveHidden: (key: WorkspaceTabKey, to: RouteLocationRaw) => Promise<void>
  /** Tells core/overlay/panes which panes there are (the frame calls it when it is mounted again). */
  publish: () => void
}

// The history entry of a tab's address carries the tab's key, because one address can belong to two tabs
// (`/settings/project` opened inside the Settings tab).
const STAMP = 'fgTab'

function historyState(): Record<string, unknown> | null {
  return typeof window === 'undefined' ? null : (window.history.state as Record<string, unknown> | null)
}

function stampOf(to: { fullPath: string }): WorkspaceTabKey | null {
  const state = historyState()
  const key = state?.current === to.fullPath ? state[STAMP] : null
  return isTabKey(key) ? key : null
}

function stamp(to: { fullPath: string }, key: WorkspaceTabKey): void {
  const state = historyState()
  if (state?.current === to.fullPath && state[STAMP] !== key) window.history.replaceState({ ...state, [STAMP]: key }, '')
}

const locationOf = (route: { path: string; query: RouteLocationNormalized['query']; hash: string }) =>
  ({ path: route.path, query: route.query, hash: route.hash })

const installed = new WeakMap<Router, Workspace>()

export function installWorkspace(router: Router): Workspace {
  const known = installed.get(router)
  if (known) return known

  const { isDesktop } = useDevice()
  const tabs = shallowRef<readonly WorkspaceTab[]>([])
  const current = ref<WorkspaceTabKey>(DESIGNER_PANE)
  const active = computed(() => tabs.value.length > 0)
  /** The tab a move of our own is meant for, by the address it asks for. */
  let intent: { key: WorkspaceTabKey; fullPath: string } | null = null
  let closing: WorkspaceTabKey | null = null
  /** The Designer's route read back after a refresh, until the first move is over. */
  let restored: RouteLocationNormalizedLoaded | null = null
  /** The move held back while a background tab asks about its unsaved edits, and the tabs that have let it go. */
  let held: RouteLocationNormalized | null = null
  const released = new Set<WorkspaceTabKey>()

  const find = (key: WorkspaceTabKey) => tabs.value.find((tab) => tab.key === key)

  /** The tab an address belongs to, or null when it is outside the workspace. */
  function tabFor(to: { path: string; fullPath: string }): WorkspaceTabKey | null {
    if (!isDesktop.value) return null
    if (tabDef(DESIGNER_PANE).accepts(to.path)) return DESIGNER_PANE
    if (!active.value && !restored) return null
    const meant = intent?.fullPath === to.fullPath ? intent.key : stampOf(to)
    if (meant && tabDef(meant).accepts(to.path)) return meant
    // A link inside a tab stays in it as long as the tab can show the address.
    if (active.value && tabDef(current.value).accepts(to.path)) return current.value
    return WORKSPACE_TABS.find((def) => def.accepts(to.path))?.key ?? null
  }

  function publish(): void {
    if (active.value) setPanes(current.value, tabs.value.map((tab) => tab.key))
    else setPanes(null)
  }

  function show(key: WorkspaceTabKey, to: RouteLocationNormalizedLoaded): void {
    const next = [...tabs.value]
    if (!next.length && key !== DESIGNER_PANE && restored) next.push({ key: DESIGNER_PANE, route: shallowRef(restored) })
    const tab = next.find((item) => item.key === key)
    if (tab) tab.route.value = to
    else next.push({ key, route: shallowRef(to) })
    if (next.length !== tabs.value.length) tabs.value = next
    current.value = key
    stamp(to, key)
    saveWorkspaceSession(find(DESIGNER_PANE)!.route.value.fullPath)
    publish()
  }

  function end(): void {
    if (!active.value) return
    tabs.value = []
    current.value = DESIGNER_PANE
    saveWorkspaceSession(null)
    publish()
  }

  setPaneStaysRule((pane, to) => {
    if (!active.value || pane === closing) return false
    const target = tabFor(to)
    return target !== null && target !== pane
  })

  // A refresh keeps the history entry with its stamp; an address typed in or opened from a link has none.
  async function restoreDesigner(to: RouteLocationNormalized): Promise<RouteLocationNormalizedLoaded | null> {
    if (!isDesktop.value || !isTabKey(historyState()?.[STAMP]) || tabDef(DESIGNER_PANE).accepts(to.path)) return null
    if (!WORKSPACE_TABS.some((def) => def.accepts(to.path))) return null
    const saved = readWorkspaceSession()
    const route = saved ? router.resolve(saved) : null
    if (!route || !tabDef(DESIGNER_PANE).accepts(route.path)) return null
    try { return await loadRouteLocation(route) } catch { return null }
  }

  router.beforeEach(async (to, from) => {
    if (from === START_LOCATION) { restored = await restoreDesigner(to); return true }
    if (!active.value) return true
    // The shown tab has answered for itself (useUnsavedLeaveGuard); a background tab about to lose its screen has not.
    const target = tabFor(to)
    if (target === null) released.add(current.value)
    const losing = tabs.value.filter((tab) => tab.key !== current.value
      && (target === null || (tab.key === target && tab.route.value.fullPath !== to.fullPath)))
    const asking = losing.find((tab) => !released.has(tab.key) && paneHolds(tab.key))
    if (!asking) return true
    held = to
    intent = { key: asking.key, fullPath: asking.route.value.fullPath }
    return locationOf(asking.route.value)
  })

  router.afterEach((to, _from, failure) => {
    if (failure) {
      held = null
      released.clear()
      return
    }
    const target = tabFor(to)
    intent = null
    if (target === null) end()
    else show(target, to as RouteLocationNormalizedLoaded)
    restored = null
    if (!held) { released.clear(); return }
    // The tab with the unsaved edits is on screen now: go on with the held move, which has it ask.
    const next = locationOf(held)
    held = null
    void nextTick(() => router.push(next)).catch(() => undefined)
  })

  async function openTab(key: WorkspaceTabKey): Promise<boolean> {
    if (active.value && current.value === key) return true
    const target = find(key)?.route.value ?? router.resolve(tabDef(key).home)
    const mine = { key, fullPath: target.fullPath }
    intent = mine
    // `force`: two tabs may be on the same address.
    try { await router.push({ ...locationOf(target), force: true }) } catch { /* Not moved: answered below. */ }
    if (intent === mine) intent = null
    return active.value && current.value === key
  }

  function drop(key: WorkspaceTabKey): void {
    tabs.value = tabs.value.filter((tab) => tab.key !== key)
    publish()
  }

  async function closeTab(key: WorkspaceTabKey): Promise<boolean> {
    if (key === DESIGNER_PANE || !find(key)) return false
    const { canClose } = tabDef(key)
    if (canClose && !(await canClose())) return false
    if (current.value !== key) {
      if (!paneHolds(key)) { drop(key); return true }
      // Its unsaved edits are asked about on its own screen.
      if (!(await openTab(key))) return false
      await nextTick()
    }
    const index = tabs.value.findIndex((tab) => tab.key === key)
    const before = tabs.value[index - 1]
    if (!before) return false
    closing = key
    try {
      if (!(await openTab(before.key))) return false
    } finally {
      closing = null
    }
    drop(key)
    return true
  }

  async function canLeave(): Promise<boolean> {
    const from = current.value
    for (const { key } of tabs.value) {
      if (!paneHolds(key)) continue
      if (!(await openTab(key))) return false
      await nextTick()
      if (!(await askPane(key))) return false
    }
    // Ended while a question was open (signed out, for one): there is nothing left to replace.
    if (!active.value) return false
    await openTab(from)
    return true
  }

  async function moveHidden(key: WorkspaceTabKey, to: RouteLocationRaw): Promise<void> {
    const tab = find(key)
    if (!tab) return
    const target = router.resolve(to, tab.route.value)
    if (!tabDef(key).accepts(target.path)) return
    try {
      const loaded = await loadRouteLocation(target)
      if (find(key) === tab && current.value !== key) tab.route.value = loaded
    } catch { /* The tab stays where it is. */ }
  }

  const workspace: Workspace = { active, current, tabs, openTab, closeTab, canLeave, moveHidden, publish }
  installed.set(router, workspace)
  // Installed on a router that is already somewhere.
  const at = router.currentRoute.value
  if (at !== START_LOCATION && tabFor(at) !== null) show(DESIGNER_PANE, at)
  return workspace
}
