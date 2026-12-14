import { computed, reactive, readonly, type InjectionKey } from 'vue'

// Where the mobile screen is: the shown tab, the step of the Home tab, and the Flow whose chat is open. Shared by the
// mobile shell and its panes (Git and Files work on `flow`).

export const MOBILE_TABS = ['home', 'chat', 'git', 'files', 'more'] as const
export type MobileTab = (typeof MOBILE_TABS)[number]
export type MobileHomeStep = 'home' | 'projects' | 'flows'

export interface MobileFlow {
  projectId: string
  /** The Group (v0.1 module) tree node id. */
  moduleId: string
  /** The Flow's v0.1 group id: what the chat, Git and file parts take as their `groupId`. */
  flowId: string
  flowName: string
}

const state = reactive<{ tab: MobileTab; homeStep: MobileHomeStep; flow: MobileFlow | null; treeRevision: number }>({
  tab: 'home',
  homeStep: 'home',
  flow: null,
  // bumped when a Project's tree changed on the server (a Flow named or renamed, …): the mobile tree reads it again.
  treeRevision: 0,
})

function showTab(tab: MobileTab): void {
  state.tab = tab
}

function showHome(step: MobileHomeStep = 'home'): void {
  state.homeStep = step
  state.tab = 'home'
}

function openFlow(flow: MobileFlow): void {
  state.flow = { ...flow }
  state.tab = 'chat'
}

/** Forgets the open Flow unless it belongs to `projectId`. */
function keepFlowOf(projectId: string | null): void {
  if (state.flow && state.flow.projectId !== projectId) state.flow = null
}

/** The open Flow takes the name the server gave it (nothing changes when another Flow is open). */
function renameFlow(flowId: string, flowName: string): void {
  if (state.flow && state.flow.flowId === flowId && state.flow.flowName !== flowName) state.flow = { ...state.flow, flowName }
}

/** A Project's tree changed on the server: the mobile tree reads it again. */
function refreshTree(): void {
  state.treeRevision += 1
}

const context = {
  state: readonly(state),
  /** The open Flow as the Designer parts take it (`FlowRef`). */
  flowRef: computed(() => (state.flow ? { groupId: state.flow.flowId, name: state.flow.flowName } : null)),
  showTab,
  showHome,
  openFlow,
  keepFlowOf,
  renameFlow,
  refreshTree,
}

export type MobileContext = typeof context

export function useMobileContext(): MobileContext {
  return context
}

/** What the tablet layout gives the chat head: its ☰ (list sidebar / drawer) and ⑂ (Git · Files) buttons. */
export interface MobileTabletChrome {
  readonly visible: boolean
  readonly listShown: boolean
  readonly toolOpen: boolean
  toggleList(): void
  toggleTool(): void
}

export const MOBILE_TABLET_CHROME: InjectionKey<MobileTabletChrome> = Symbol('mobileTabletChrome')
