// The header memo button of a v0.1 document next to the document window host, and the windows the host draws.
import type { VueWrapper } from '@vue/test-utils'
import MemoButton from '@/features/designer/inspector/features/memo/MemoButton.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { DocumentWindows } from '@/features/documentWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'

/** The selection of a v0.1 Flow's document: the target the memo server of `memoDocumentServer` answers for. */
export const MEMO_TARGET: InspectorTarget = targetOf(SELECTIONS.sequence)

export const MEMO_BUTTON = '[data-test="designer-inspector-memo"]'

/** Mount the document window host, then the button on `target` (the project event stream is open). Reads are not awaited. */
export async function mountMemoButton(target: InspectorTarget = MEMO_TARGET): Promise<VueWrapper> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  await mountApp(DocumentWindows)
  const { wrapper } = await mountApp(MemoButton, { props: { target } })
  frames.open()
  return wrapper
}

/** The document windows on the screen as `[doc id, mode]`, in the order the host draws them. */
export function openedDocumentWindows(): string[][] {
  return [...document.body.querySelectorAll('[data-test="document-window"]')].map((win) => [win.getAttribute('data-doc') ?? '', win.getAttribute('data-mode') ?? ''])
}
