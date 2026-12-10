// The Inspector documents tab on screen: the tab, or the whole Frame, mounted with the project stream faked, readers of what it
// shows and opened, and the clean start.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import DocumentsTab from '@/features/designer/inspector/features/documents/DocumentsTab.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { closeAllDocumentWindows, documentIoForget, documentWindowList } from '@/features/documentWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export interface DocumentsScreen {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
}

/** Mount the documents tab alone on a target and wait until its reads are answered. */
export async function documentsMountTab(target: InspectorTarget): Promise<DocumentsScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DocumentsTab, { props: { target } })
  frames.open()
  await settle(2)
  return { wrapper, frames }
}

/** Mount the whole Frame (the real registry) on a selection and wait until its reads are answered. */
export async function documentsMountFrame(selection: FlowGraphSelection): Promise<DocumentsScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection } })
  frames.open()
  await settle(2)
  return { wrapper, frames }
}

/** Forget the windows and the upload buttons' document state that earlier tests left. */
export function documentsResetWindows(): void {
  closeAllDocumentWindows()
  documentIoForget()
}

export const documentsFind = (wrapper: VueWrapper, name: string) => wrapper.find(`[data-test="${name}"]`)
export const documentsTexts = (wrapper: VueWrapper, name: string): string[] => wrapper.findAll(`[data-test="${name}"]`).map((item) => item.text())
export const documentsPaneState = (wrapper: VueWrapper) => documentsFind(wrapper, 'inspector-pane-state')
/** The document windows open, as [doc id, mode]. */
export const documentsOpened = (): string[][] => documentWindowList().map((win) => [win.docId, win.mode])
