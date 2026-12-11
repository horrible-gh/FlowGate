// The Inspector work plan summary on screen: the tab or the whole Frame mounted with the project stream faked, readers of what it opened, and the clean start.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import WorkPlanTab from '@/features/designer/inspector/features/workPlan/WorkPlanTab.vue'
import type { InspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { forgetWorkPlanOpeners } from '@/features/designer/inspector/openDocument'
import { closeAllDocumentWindows, documentHistoryWindowList, documentIoForget, documentWindowList } from '@/features/documentWindow'
import { closeAllWorkPlanEditWindows, workPlanEditWindowList } from '@/features/workPlanWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { PLAN_FLOWS, WP_EMPTY_NODE, WP_NODE, planSelection } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { installInspectorFeatureMessages, selectionOf, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export interface PlanScreen {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
}

/** The target of a plan node in a shared Flow (the plan on show in the sequence Flow by default). */
export function planTarget(flow: keyof typeof PLAN_FLOWS = 'sequence', node: FlowGraphNode = WP_NODE): InspectorTarget {
  return targetOf(planSelection(flow, node))
}

/** A placed work plan card whose plan line has no document yet (the line offers the "[Write]" button). */
export function emptyPlanCard(): InspectorTarget {
  const node: FlowGraphNode = {
    ...WP_EMPTY_NODE,
    id: 'gn_wp_empty',
    definition: { nodeType: 'document', docType: 'WP', paletteItemId: null, label: '작업계획', assignee: null, rootBound: false },
    cardDocuments: [{ slot: 'plan', docType: 'WP', author: 'human', docId: null, title: '작업계획', status: null, docReviewStatus: null }],
  }
  return targetOf(selectionOf({ ...PLAN_FLOWS.sequence, nodes: [...PLAN_FLOWS.sequence.nodes, node] }, node.id))
}

/** Mount the plan summary part alone on a target and wait until its read is answered. */
export async function mountPlanTab(target: InspectorTarget, locale?: 'ko' | 'en' | 'ja'): Promise<PlanScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(WorkPlanTab, { props: { target }, locale })
  frames.open()
  await settle(2)
  return { wrapper, frames }
}

/** Mount the whole Frame (the real registry, or the given one) on a selection and wait until its reads are answered. */
export async function mountPlanFrame(selection: FlowGraphSelection, registry?: InspectorRegistry): Promise<PlanScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: registry ? { selection, registry } : { selection } })
  frames.open()
  await settle(2)
  return { wrapper, frames }
}

/** Forget the windows, the work plan opener verdicts and the upload buttons' document state that earlier tests left. */
export function resetPlanWindows(): void {
  closeAllDocumentWindows()
  closeAllWorkPlanEditWindows()
  forgetWorkPlanOpeners()
  documentIoForget()
}

export const planFind = (wrapper: VueWrapper, name: string) => wrapper.find(`[data-test="${name}"]`)
/** The pane state (loading / error) inside the plan summary section. */
export const planPaneState = (wrapper: VueWrapper) => planFind(wrapper, 'inspector-work-plan').find('[data-test="inspector-pane-state"]')
export const planLineOf = (wrapper: VueWrapper) => wrapper.get('[data-test="inspector-slot"][data-slot="plan"]')

/** The plans open in their work plan edit windows. */
export const openedWorkPlans = (): string[] => workPlanEditWindowList().map((win) => win.docId)
/** The document windows open, as [doc id, mode]. */
export const openedDocuments = (): string[][] => documentWindowList().map((win) => [win.docId, win.mode])
/** The documents whose review history window is open. */
export const openedHistories = (): string[] => documentHistoryWindowList().map((win) => win.docId)
