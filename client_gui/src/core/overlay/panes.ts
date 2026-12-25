// Which screen of the workspace (app/workspace) is shown now. The workspace keeps the Designer and the other tab
// screens mounted side by side and draws one of them; the parts that live outside their own screen — windows and popups
// teleported to <body>, listeners on the document — read here whether the screen they belong to is the shown one.
// Pure state: no router, no API. Without a workspace (a plain page, the mobile frame, a part mounted alone) every pane
// counts as shown.
import { defineComponent, inject, provide, ref, shallowReactive, watch, type InjectionKey } from 'vue'

export const DESIGNER_PANE = 'designer'
export const SETTINGS_PANE = 'settings'

/** The pane on screen, or null with no workspace. */
export const currentPane = ref<string | null>(null)
/** The panes the workspace holds now. */
const openPanes = ref<readonly string[]>([])

/** Told by the workspace whenever its tabs or the shown tab change; `null` when there is no workspace on screen. */
export function setPanes(current: string | null, open: readonly string[] = []): void {
  openPanes.value = open
  currentPane.value = current
}

/** The parts of a pane that is no longer open (its tab was closed) are shown wherever the person is. */
export function isPaneShown(pane: string | null | undefined): boolean {
  return currentPane.value === null || pane == null || pane === currentPane.value || !openPanes.value.includes(pane)
}

/** Whether the Designer is open but another tab is shown: its document listeners leave that tab's input alone. */
export function designerHidden(): boolean {
  return !isPaneShown(DESIGNER_PANE)
}

/**
 * Whether a press lands on a workspace tab (marked `data-pane-switch` on the taskbar). The press comes before the switch,
 * while the Designer is still the shown one; an edit that ends on a press elsewhere stays open for it.
 */
export function isPaneSwitch(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest('[data-pane-switch]') !== null
}

/** Whether a target is in the workspace's bar (marked `data-workspace-bar`), which a dialog of one tab may leave in use. */
export function isWorkspaceBar(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest('[data-workspace-bar]') !== null
}

const PANE_KEY: InjectionKey<string> = Symbol('workspace-pane')

/** The pane the calling component is drawn in, or null for a part mounted beside the panes (App). */
export function usePane(): string | null {
  return inject(PANE_KEY, null)
}

export function providePane(pane: string): void {
  provide(PANE_KEY, pane)
}

/** Everything inside belongs to `pane`, although it is mounted outside that pane's screen. */
export const PaneScope = defineComponent({
  name: 'PaneScope',
  props: { pane: { type: String, required: true } },
  setup(props, { slots }) {
    providePane(props.pane)
    return () => slots.default?.()
  },
})

/** A popup does not outlive the screen it was opened over. */
export function closeWithPane(close: () => void): void {
  watch(currentPane, () => close(), { flush: 'sync' })
}

/** A hidden pane keeps its layout (canvas size, scroll places), so it is not `display: none`. Goes with `inert`. */
export const HIDDEN_PANE_STYLE = Object.freeze({ visibility: 'hidden', opacity: '0', pointerEvents: 'none' } as const)

/* ── unsaved edits of a pane ── */

// Reactive, so the mark on the tab follows a screen that comes or goes as well as its edits.
const holds = shallowReactive(new Map<symbol, { pane: string; holds: () => boolean; ask: () => Promise<boolean> }>())

/**
 * `check` answers whether the pane still has unsaved edits, `ask` puts the question about them (`true` lets them go);
 * without `ask` they are kept. The returned function takes it away again.
 */
export function holdPane(pane: string, check: () => boolean, ask: () => Promise<boolean> = async () => false): () => void {
  const id = Symbol(pane)
  holds.set(id, { pane, holds: check, ask })
  return () => { holds.delete(id) }
}

export function paneHolds(pane: string): boolean {
  return [...holds.values()].some((entry) => entry.pane === pane && entry.holds())
}

/** Has a pane ask about its unsaved edits when no router move does; answers whether they may go. */
export async function askPane(pane: string): Promise<boolean> {
  for (const entry of [...holds.values()]) {
    if (entry.pane === pane && entry.holds() && !(await entry.ask())) return false
  }
  return true
}

type StaysRule = (pane: string, to: { path: string; fullPath: string }) => boolean
let staysRule: StaysRule | null = null

/** Set by the workspace: whether a pane stays mounted, as it is, when the address moves to `to`. */
export function setPaneStaysRule(rule: StaysRule | null): void {
  staysRule = rule
}

export function paneStays(pane: string | null, to: { path: string; fullPath: string }): boolean {
  return pane !== null && staysRule !== null && staysRule(pane, to)
}
