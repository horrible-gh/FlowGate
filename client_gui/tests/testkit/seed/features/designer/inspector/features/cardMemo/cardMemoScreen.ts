// The Inspector Frame on a stored card with a card memo server behind it, and the DOM of the card memo lines and windows.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { cardDoc, cardGraph, cardLine, cardNode, mountCardFrame, serveCardLinesOnly } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { CARD_MEMO_NODE, cardMemoServer, type CardMemoRow, type CardMemoServer, type CardMemoServerOptions } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoServer'
import { settle } from '@testkit/time/settle'

/** The stored card the memo specs select: a task card with its instruction line. */
export const MEMO_CARD: FlowGraphNode = cardNode(CARD_MEMO_NODE, 'T', [cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: true })])

/** The quiet answers of the Frame's other reads, then the memo server (answer reads before mounting). */
export function serveMemoCard(rows?: readonly CardMemoRow[], options?: CardMemoServerOptions): CardMemoServer {
  serveCardLinesOnly()
  return cardMemoServer(rows, options)
}

export interface MountMemoCardOptions {
  node?: FlowGraphNode
  viewMode?: string
  ownership?: string
}

/** Mount the Frame on the card (draft view of a Graph Flow unless said) and wait for its reads. */
export async function mountMemoCard(options: MountMemoCardOptions = {}): Promise<VueWrapper> {
  const node = options.node ?? MEMO_CARD
  const frame = await mountCardFrame(node, cardGraph(node, options.viewMode, options.ownership))
  await settle()
  return frame
}

export const memoByTest = (id: string, root: ParentNode = document.body): HTMLElement | null => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
export const memoAllByTest = (id: string, root: ParentNode = document.body): HTMLElement[] => [...root.querySelectorAll<HTMLElement>(`[data-test="${id}"]`)]
export const memoTextOf = (element: Element | null | undefined): string | null => element?.textContent?.replace(/\s+/g, ' ').trim() ?? null
export function memoIsDisabled(id: string, root: ParentNode = document.body): boolean {
  const element = memoByTest(id, root) as HTMLButtonElement | null
  if (!element) throw new Error(`no element ${id}`)
  return element.disabled
}

/** Click an element on the screen and wait for what it sets going. */
export async function memoPress(element: HTMLElement | null): Promise<void> {
  if (!element) throw new Error('nothing to press')
  await new DOMWrapper(element).trigger('click')
  await settle(2)
}

/** Type into the field with this data-test, as a person does. */
export async function memoTypeInto(id: string, value: string): Promise<void> {
  const field = memoByTest(id)
  if (!field) throw new Error(`no field ${id}`)
  await new DOMWrapper(field).setValue(value)
  await settle()
}

/** The memo lines of the documents tab, in order. */
export const memoLines = (): HTMLElement[] => memoAllByTest('card-memo-item')

/** The ids of the memos the lines show, in order. */
export const memoLineIds = (): (string | null)[] => memoLines().map((line) => line.getAttribute('data-memo'))

/** The memo windows on the screen (a new memo's window has an empty id until it is saved). */
export const memoWindows = (): HTMLElement[] => memoAllByTest('card-memo-window')

export const memoWindowIds = (): (string | null)[] => memoWindows().map((win) => win.getAttribute('data-memo'))
