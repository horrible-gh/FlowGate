// The deploy buttons of the plan card header mounted on a deploy server, with readers of the buttons, the menu, the line and the dialog.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import WorkPlanActions from '@/features/designer/inspector/features/workPlan/WorkPlanActions.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { deployServer, deployTarget, type DeployServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

/** The feature texts, quiet reads and the project event stream, then the deploy server on top of the quiet reads. */
export function startDeployServer(): DeployServer {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
  return deployServer()
}

/** A header that shows the deploy buttons for a plan, and another kind of card (a paragraph) when `plan` is false. */
const SwitchableHeader = defineComponent({
  props: { plan: { type: Boolean, default: true }, target: { type: Object, required: true } },
  setup: (props) => () =>
    props.plan ? h(WorkPlanActions, { target: props.target as InspectorTarget }) : h('p', { 'data-test': 'other-card' }, 'other'),
})

export interface DeployScreen {
  wrapper: VueWrapper
  deployButton: () => ReturnType<VueWrapper['get']>
  redeployButton: () => ReturnType<VueWrapper['get']>
  /** The "[Redeploy ▾]" item of an operation (`add` or `cleanup`) while the menu is open, else null. */
  menuItem: (operation: string) => HTMLButtonElement | null
  menuItems: () => HTMLButtonElement[]
  /** The one line under the buttons (it does not exist while nothing is said). */
  line: () => ReturnType<VueWrapper['find']>
  /** The cleanup dialog's text, or null while it is closed. */
  dialog: () => HTMLElement | null
  openMenu: () => Promise<void>
  /** Choose a menu item (opening the menu first when it is closed). */
  pickItem: (operation: string) => Promise<void>
  clickDialog: (button: 'confirm' | 'cancel') => Promise<void>
  /** Press "[Deploy]" and let the preview, the execution and the status read again run. */
  pressDeploy: () => Promise<void>
}

function screenOf(wrapper: VueWrapper): DeployScreen {
  const body = <T extends Element>(selector: string) => document.body.querySelector<T>(selector)
  const screen: DeployScreen = {
    wrapper,
    deployButton: () => wrapper.get('[data-test="work-plan-deploy"]'),
    redeployButton: () => wrapper.get('[data-test="work-plan-redeploy"]'),
    menuItem: (operation) => body<HTMLButtonElement>(`[data-test="work-plan-redeploy-${operation}"]`),
    menuItems: () => [...document.body.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')],
    line: () => wrapper.find('[data-test="work-plan-deploy-line"]'),
    dialog: () => body<HTMLElement>('[data-test="work-plan-cleanup-dialog"]'),
    openMenu: async () => {
      await screen.redeployButton().trigger('click')
      await settle(2)
    },
    pickItem: async (operation) => {
      if (!screen.menuItem(operation)) await screen.openMenu()
      screen.menuItem(operation)!.click()
      await settle(3)
    },
    clickDialog: async (button) => {
      body<HTMLButtonElement>(`[data-test="work-plan-cleanup-${button}"]`)!.click()
      await settle(3)
    },
    pressDeploy: async () => {
      await screen.deployButton().trigger('click')
      await settle(3)
    },
  }
  return screen
}

/** Mount the buttons on a target (the Graph plan card by default) and wait for the first status read. */
export async function mountDeployActions(target: InspectorTarget = deployTarget()): Promise<DeployScreen> {
  const { wrapper } = await mountApp(WorkPlanActions, { props: { target } })
  await settle(3)
  return screenOf(wrapper)
}

/** The same, inside a header that can swap the plan for another kind of card. */
export async function mountSwitchableDeployActions(target: InspectorTarget = deployTarget()): Promise<DeployScreen> {
  const { wrapper } = await mountApp(SwitchableHeader, { props: { plan: true, target } })
  await settle(3)
  return screenOf(wrapper)
}
