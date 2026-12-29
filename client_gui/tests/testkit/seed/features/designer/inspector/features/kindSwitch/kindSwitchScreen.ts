// The kind switch mounted alone or inside the Inspector frame, with the targets and helpers its specs share: open the menu, pick the other kind, read the line.
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import KindSwitchAction from '@/features/designer/inspector/features/kindSwitch/KindSwitchAction.vue'
import { INSPECTOR_HOST, type InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import {
  SELECTIONS,
  UNASSIGNED_GRAPH,
  UNASSIGNED_REQ_NODE,
  installInspectorFeatureMessages,
  selectionOf,
  targetOf,
} from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { FLOW, ROOT_B } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

/** Each switch names itself (its `x-canvas-client-id`) to the converter and in its refresh intent. */
export const SWITCH_ID = expect.stringMatching(/^kind_[a-z0-9]+$/)
export const SWITCHED = { kind: 'refresh-flow', flowId: FLOW, originClientId: SWITCH_ID }

export const TARGET_R = targetOf(SELECTIONS.unassigned)

/** The unassigned root as a B document: what the Canvas gives after an R -> B switch. */
export const B_NODE: FlowGraphNode = {
  ...UNASSIGNED_REQ_NODE,
  id: `doc:${ROOT_B}`,
  docType: 'B',
  document: { ...UNASSIGNED_REQ_NODE.document!, docId: ROOT_B, typeCode: 'B' },
}
export const TARGET_B = targetOf(selectionOf({ ...UNASSIGNED_GRAPH, nodes: [B_NODE] }, B_NODE.id))

/** The same root Node on a Flow of the given ownership and view. */
export const rootOn = (graph: Pick<FlowGraph, 'ownership' | 'viewMode' | 'viewRevisionNo' | 'latestRevisionNo'>, node: FlowGraphNode = UNASSIGNED_REQ_NODE) =>
  selectionOf({ ...UNASSIGNED_GRAPH, ...graph, nodes: [node] }, node.id)

/** The B root on a Flow of the given ownership and view. */
export const bOn = (graph: Pick<FlowGraph, 'ownership' | 'viewMode'>) => rootOn(graph, B_NODE)

export interface SwitchScreen {
  wrapper: VueWrapper
  /** The server side of the project event stream; it is not open until `frames.open()`. */
  frames: ProjectEventFrames
  /** The intents the switch asked of its host (the part mounted alone). */
  intents: InspectorHostIntent[]
  find: (test: string) => DOMWrapper<Element>
  /** The kind badge that opens the menu. */
  openButton: () => DOMWrapper<Element>
  /** The one line beside the badge (a refusal). */
  line: () => DOMWrapper<Element>
  /** Open the badge menu and pick the other kind. */
  pickOther: () => Promise<void>
  /** Pick the other kind and see that no confirmation opened on the way. */
  switchKind: () => Promise<void>
}

/** Buttons of the confirmation dialogs open in the document; `BROAD_DIALOGS` also counts any dialog role. */
export const NARROW_DIALOGS = '.ui-confirm-actions button'
export const BROAD_DIALOGS = '.ui-confirm-actions button, [role="dialog"] button'
export const confirmButtons = (selector: string = NARROW_DIALOGS): HTMLButtonElement[] =>
  [...document.body.querySelectorAll<HTMLButtonElement>(selector)]

export const confirmText = (): string => document.body.querySelector('.ui-confirm-message')?.textContent ?? ''

/** A menu item of the open kind menu (the menu is drawn outside the part). */
export const menuItem = (kind: 'R' | 'B'): HTMLButtonElement | null =>
  document.body.querySelector<HTMLButtonElement>(`[data-test="kind-switch-item-${kind}"]`)

/** Wrap a mounted wrapper (the part, the frame or a column holding it) with the switch helpers. */
export function switchScreenOf(wrapper: VueWrapper, frames: ProjectEventFrames, intents: InspectorHostIntent[]): SwitchScreen {
  const find = (test: string) => wrapper.find(`[data-test="${test}"]`)
  const openButton = () => find('kind-switch-open')
  const pickOther = async () => {
    await openButton().trigger('click')
    await settle(2)
    const to = openButton().attributes('data-to') as 'R' | 'B'
    menuItem(to)?.click()
    await settle(2)
  }
  return {
    wrapper,
    frames,
    intents,
    find,
    openButton,
    line: () => find('kind-switch-line'),
    pickOther,
    switchKind: async () => {
      await pickOther()
      expect(confirmButtons()).toEqual([])
    },
  }
}

/** Mount the switch part alone on a target; it asks its host through `intents`. */
export async function mountSwitch(target: InspectorTarget = TARGET_R, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<SwitchScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const intents: InspectorHostIntent[] = []
  const { wrapper } = await mountApp(KindSwitchAction, {
    props: { target },
    provide: { [INSPECTOR_HOST as symbol]: { request: (intent: InspectorHostIntent) => { intents.push(intent) } } },
    locale,
  })
  await settle(2)
  return switchScreenOf(wrapper, frames, intents)
}

/** Mount the whole Inspector frame (the real registry) on a selection. */
export async function mountKindSwitchFrame(selection: FlowGraphSelection | null): Promise<SwitchScreen> {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection } })
  await settle(2)
  return switchScreenOf(wrapper, frames, [])
}
