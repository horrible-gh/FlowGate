import { computed, reactive, readonly } from 'vue'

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

const state = reactive<{ tab: MobileTab; homeStep: MobileHomeStep; flow: MobileFlow | null }>({
  tab: 'home',
  homeStep: 'home',
  flow: null,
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

const context = {
  state: readonly(state),
  /** The open Flow as the Designer parts take it (`FlowRef`). */
  flowRef: computed(() => (state.flow ? { groupId: state.flow.flowId, name: state.flow.flowName } : null)),
  showTab,
  showHome,
  openFlow,
  keepFlowOf,
}

export type MobileContext = typeof context

export function useMobileContext(): MobileContext {
  return context
}
