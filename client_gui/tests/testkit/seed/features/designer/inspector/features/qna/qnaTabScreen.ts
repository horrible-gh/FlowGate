// The Q&A tab on screen: the tab (with the window host beside it) or the whole Frame mounted with the project stream faked, and readers of what the tab shows.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { QnaTabWithWindows } from '@testkit/seed/features/designer/inspector/features/qna/qnaWindowsHost'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { qnaWindowOf } from '@testkit/seed/features/qna/qnaWindowScreen'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export interface qnaTabScreenShape {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
}

/** Mount the tab together with the window host the Frame lays out beside it, and wait until its reads are answered. */
export async function qnaMountTab(target: InspectorTarget, locale?: 'ko' | 'en' | 'ja'): Promise<qnaTabScreenShape> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(QnaTabWithWindows, { props: { target }, locale })
  frames.open()
  await settle(3)
  return { wrapper, frames }
}

/** Mount the whole Frame on a selection and wait until its reads are answered. */
export async function qnaMountFrame(selection: FlowGraphSelection): Promise<qnaTabScreenShape> {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection } })
  frames.open()
  await settle(3)
  return { wrapper, frames }
}

// --- The list -------------------------------------------------------------------------------------------------------

export const qnaItemEl = (wrapper: VueWrapper, id: number) => wrapper.find(`[data-test="qna-item"][data-item="${id}"]`)
/** The questions in display order as [id, state]. */
export const qnaOrder = (wrapper: VueWrapper): [number, string | undefined][] =>
  wrapper.findAll('[data-test="qna-item"]').map((el) => [Number(el.attributes('data-item')), el.attributes('data-state')])
export const qnaIds = (wrapper: VueWrapper): number[] => wrapper.findAll('[data-test="qna-item"]').map((el) => Number(el.attributes('data-item')))

/** Open the question's window with its open button (a window already open stays). */
export async function qnaOpenWindow(wrapper: VueWrapper, id: number): Promise<HTMLElement> {
  if (!qnaWindowOf(id)) {
    await qnaItemEl(wrapper, id).get('[data-test="qna-open"]').trigger('click')
    await settle(3)
  }
  const win = qnaWindowOf(id)
  if (!win) throw new Error(`window ${id} not opened`)
  return win
}

// --- The question line ----------------------------------------------------------------------------------------------

export const qnaAskInput = (wrapper: VueWrapper) => wrapper.get('input[data-test="qna-ask-input"]')
export const qnaAskButton = (wrapper: VueWrapper) => wrapper.get('[data-test="qna-ask-submit"]')
export const qnaAskFailure = (wrapper: VueWrapper) => wrapper.find('[data-test="qna-ask-failure"]')
export const qnaAskValue = (wrapper: VueWrapper): string => (qnaAskInput(wrapper).element as HTMLInputElement).value

/** Write a question on the line, press [+] and wait until the reads after it are back. */
export async function qnaAsk(wrapper: VueWrapper, text: string): Promise<void> {
  await qnaAskInput(wrapper).setValue(text)
  await qnaAskButton(wrapper).trigger('click')
  await settle(3)
}

// --- The Frame's tabs -----------------------------------------------------------------------------------------------

const tabButtons = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]')
export const qnaTabLabels = (wrapper: VueWrapper): string[] => tabButtons(wrapper).map((tab) => tab.text())

/** Open the Q&A tab (its label may carry a number). */
export async function qnaOpenTab(wrapper: VueWrapper): Promise<void> {
  const tab = tabButtons(wrapper).find((item) => item.text().startsWith('Q&A'))
  if (!tab) throw new Error('the Q&A tab is not shown')
  await tab.trigger('click')
  await settle(3)
}
