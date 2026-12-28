// the Commit reflection window (one per card) and the Compare files window (one per card file), kept like the document windows:
// module state of this tab, opening one again brings it back. Both are modeless and view-only; the card screen stays
// usable while they are open. Nothing here reads the server (the windows do).
import { reactive } from 'vue'
import { documentErrorOf } from '@/features/document'
import type { ReflectionChangeType } from './reflectionApi'
import { reflectionErrorKey, type ReflectionErrorKey } from './reflectionModel'

/** A card named by its kind (a message key) and its number in the Flow (`#3`). */
export interface ReflectionCardName {
  readonly labelKey: string
  readonly local: string
}

/** The card behind a window: the Flow and the card key the API addresses, and its title for the window's heading. */
export interface ReflectionCard {
  readonly flowId: string
  readonly nodeKey: string
  readonly title: string
  /** The heading in place of the title (a join is named by its number). */
  readonly heading?: ReflectionCardName | null
  /** The Flow's cards by their key, to name the line a join's merge brought in. */
  readonly sources?: Readonly<Record<string, ReflectionCardName>>
}

interface WindowBase {
  readonly key: string
  readonly card: ReflectionCard
  minimized: boolean
  readonly x: number
  readonly y: number
  raise: number
}

export type ReflectionResultWin = WindowBase

export interface ReflectionDiffRequest {
  readonly fileId: number
  readonly path: string
  readonly changeType: ReflectionChangeType
  readonly commitShort: string
}

export interface ReflectionDiffWin extends WindowBase {
  readonly file: ReflectionDiffRequest
}

const CASCADE_STEPS = 6
const CASCADE_PX = 28
const RESULT_ORIGIN = { x: 320, y: 110 }
const DIFF_ORIGIN = { x: 380, y: 150 }

const resultWindows = reactive<ReflectionResultWin[]>([])
const diffWindows = reactive<ReflectionDiffWin[]>([])
let cascade = 0

const resultKey = (card: ReflectionCard) => `${card.flowId}\n${card.nodeKey}`
const diffKey = (card: ReflectionCard, fileId: number) => `${resultKey(card)}\n${fileId}`
const offset = () => (cascade++ % CASCADE_STEPS) * CASCADE_PX

export const reflectionResultWindowList = (): readonly ReflectionResultWin[] => resultWindows
export const reflectionDiffWindowList = (): readonly ReflectionDiffWin[] => diffWindows

/** Opens the card's Commit reflection window; one already open is brought back. */
export function openReflectionResultWindow(card: ReflectionCard): void {
  if (!card.flowId || !card.nodeKey) return
  const key = resultKey(card)
  const open = resultWindows.find((win) => win.key === key)
  if (open) {
    open.minimized = false
    open.raise += 1
    return
  }
  const step = offset()
  resultWindows.push({ key, card, minimized: false, x: RESULT_ORIGIN.x + step, y: RESULT_ORIGIN.y + step, raise: 0 })
}

/** Opens the Compare files window of one file of the card; one already open is brought back. */
export function openReflectionDiffWindow(card: ReflectionCard, file: ReflectionDiffRequest): void {
  if (!card.flowId || !card.nodeKey) return
  const key = diffKey(card, file.fileId)
  const open = diffWindows.find((win) => win.key === key)
  if (open) {
    open.minimized = false
    open.raise += 1
    return
  }
  const step = offset()
  diffWindows.push({ key, card, file, minimized: false, x: DIFF_ORIGIN.x + step, y: DIFF_ORIGIN.y + step, raise: 0 })
}

export function setReflectionResultMinimized(key: string, minimized: boolean): void {
  const win = resultWindows.find((item) => item.key === key)
  if (win) win.minimized = minimized
}

export function setReflectionDiffMinimized(key: string, minimized: boolean): void {
  const win = diffWindows.find((item) => item.key === key)
  if (win) win.minimized = minimized
}

export function closeReflectionResultWindow(key: string): void {
  const index = resultWindows.findIndex((win) => win.key === key)
  if (index !== -1) resultWindows.splice(index, 1)
}

export function closeReflectionDiffWindow(key: string): void {
  const index = diffWindows.findIndex((win) => win.key === key)
  if (index !== -1) diffWindows.splice(index, 1)
}

/** Closes every Commit reflection window (sign-out, tests). */
export function closeAllReflectionWindows(): void {
  resultWindows.splice(0, resultWindows.length)
  diffWindows.splice(0, diffWindows.length)
  cascade = 0
}

/** A failed reflection call -> the message key under `gui.reflection_window.error.*`. */
export function reflectionErrorOf(error: unknown): ReflectionErrorKey {
  const read = documentErrorOf(error)
  return reflectionErrorKey(read.status, read.code, read.kind === 'network')
}
