// the open Q&A ↗ windows of this tab, apart from the Q&A tab that opened them. A window keeps the
// target it was opened for (its project, Flow and document), so a selection change, a tab change, a click on the
// Canvas or a focus leaving the window never closes it or moves it to another document: only its own × does. The
// Frame's window host (QnaWindowHost) draws them, one group per document; the selected target, when it is a group's
// document, refreshes the group's target (its read-only verdict and card lines).
import { reactive, shallowRef } from 'vue'
import type { QnaTarget } from './qnaTarget'

export interface QnaWindow {
  /** The window's key: its document and question. */
  readonly id: string
  readonly itemId: number
  readonly x: number
  readonly y: number
}

/** The names of the Flow the questions belong to, as the place the window was opened from knows them. */
export interface QnaWindowFlow {
  readonly flowName: string | null
  readonly projectName: string | null
}

export interface QnaWindowDocument {
  /** projectId · flowId · docId of the target. */
  readonly key: string
  /** The target the windows were opened for (the latest selected target of the same document). */
  readonly target: QnaTarget
  readonly windows: readonly QnaWindow[]
  /** The archive check of the place the windows were opened from; absent: none. */
  readonly writable?: QnaFlowWritable
  /** Kept beside the target, which the selected one replaces without knowing the names. */
  readonly flow?: QnaWindowFlow
}

/** An unsent answer. */
export interface QnaDraft {
  body: string
  picked: string | null
}

/**
 * The unsent answers by window (`QnaWindow.id`). Here and not in the component that draws the windows: the App and the
 * Inspector take turns at that when the Designer is entered or left, and the answer being written stays.
 */
export const qnaDrafts = reactive(new Map<string, QnaDraft>())

/** The key of a question's window. */
export const qnaWindowId = (key: string, itemId: number): string => `${key}\n${itemId}`

/** Whether a write about the Flow may go now (its archive answer); false = not sent. */
export type QnaFlowWritable = (flowId: string) => boolean | Promise<boolean>

/** Every document with an open window, in opening order. Replaced on each change (never changed in place). */
export const qnaWindowDocuments = shallowRef<readonly QnaWindowDocument[]>([])

/** How many Frame hosts are mounted; the app-level host draws the windows only while there is none. */
export const qnaWindowFrames = shallowRef(0)

/** The window group of a target: its document's key, or null (a target without a document has no questions). */
export function qnaWindowKey(target: Pick<QnaTarget, 'projectId' | 'flowId' | 'docId'> | null): string | null {
  return target?.docId ? [target.projectId, target.flowId, target.docId].join('\n') : null
}

let cascade = 0

/** Where the next window opens: cascaded by 28px, six places, as v7 openWin. */
export function nextQnaWindowPlace(): { x: number; y: number } {
  const offset = (cascade++ % 6) * 28
  return { x: 160 + offset, y: 140 + offset }
}

/** Opens a question's window for the target's document; a window already open stays where it is. */
export function openQnaWindow(target: QnaTarget, itemId: number, writable?: QnaFlowWritable | null, flow?: QnaWindowFlow | null): void {
  const key = qnaWindowKey(target)
  if (!key) return
  const documents = qnaWindowDocuments.value
  const shown = documents.find((entry) => entry.key === key)
  if (shown?.windows.some((win) => win.itemId === itemId)) return
  const win: QnaWindow = { id: qnaWindowId(key, itemId), itemId, ...nextQnaWindowPlace() }
  qnaWindowDocuments.value = shown
    ? documents.map((entry) => (entry === shown ? { ...entry, windows: [...entry.windows, win], ...(flow ? { flow } : {}) } : entry))
    : [...documents, { key, target, windows: [win], ...(writable ? { writable } : {}), ...(flow ? { flow } : {}) }]
}

/** Closes one window (its × / Close) with its unsent answer; the document's group goes with its last window. */
export function closeQnaWindow(key: string, itemId: number): void {
  qnaDrafts.delete(qnaWindowId(key, itemId))
  qnaWindowDocuments.value = qnaWindowDocuments.value.flatMap((entry) => {
    if (entry.key !== key) return [entry]
    const windows = entry.windows.filter((win) => win.itemId !== itemId)
    return windows.length ? [{ ...entry, windows }] : []
  })
}

/**
 * The selected target of a document with open windows becomes their target (the same document, read again); the windows
 * of the selected card's other documents take its read-only verdict and card lines, each on its own document.
 */
export function followQnaWindowTarget(target: QnaTarget | null): void {
  const key = qnaWindowKey(target)
  if (!key || !target) return
  const targets = new Map<string, QnaTarget>([[key, target]])
  for (const { docId } of target.cardDocuments) {
    const own = { ...target, docId }
    const ownKey = qnaWindowKey(own)
    if (ownKey && !targets.has(ownKey)) targets.set(ownKey, own)
  }
  const documents = qnaWindowDocuments.value
  if (!documents.some((entry) => targets.has(entry.key) && targets.get(entry.key) !== entry.target)) return
  qnaWindowDocuments.value = documents.map((entry) => ({ ...entry, target: targets.get(entry.key) ?? entry.target }))
}

/** Closes every window (a test starts clean). */
export function closeAllQnaWindows(): void {
  qnaWindowDocuments.value = []
  qnaDrafts.clear()
  cascade = 0
}
