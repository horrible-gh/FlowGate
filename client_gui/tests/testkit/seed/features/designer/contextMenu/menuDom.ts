// Reading and driving the open Designer context menu through the document: right clicks, items, states, keys.
import { settle } from '@testkit/time/settle'

/** Send a `contextmenu` event to the element; it bubbles and can be cancelled, as a real right click does. */
export function rightClick(target: EventTarget, x = 40, y = 50): MouseEvent {
  const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 2 })
  target.dispatchEvent(event)
  return event
}

export const menuEl = () => document.querySelector<HTMLElement>('[data-designer-context-menu]')

export const items = (level = 0) =>
  Array.from(document.querySelectorAll<HTMLElement>(`[data-designer-context-menu] [data-level="${level}"] [role="menuitem"]`))

/** Icon, label and arrow of each item of a panel, as the menu shows them in their own cells. */
export const itemTexts = (level = 0) =>
  items(level).map((entry) => Array.from(entry.querySelectorAll('span')).map((cell) => cell.textContent!.trim()).join(' '))

export const item = (key: string, level = 0) => items(level).find((entry) => entry.dataset.key === key)!

/** [key, aria-disabled, tooltip] of each item of a panel. */
export const states = (level = 0) => items(level).map((entry) => [entry.dataset.key, entry.getAttribute('aria-disabled'), entry.title])

/** [key, aria-disabled] of each item of a panel. */
export const disabledKeys = (level = 0) => items(level).map((entry) => [entry.dataset.key, entry.getAttribute('aria-disabled')])

/** Choose an item every way a person can: click, Enter and Space. A disabled item must ignore all three. */
export function press(entry: HTMLElement): void {
  entry.click()
  entry.focus()
  for (const key of ['Enter', ' ']) entry.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
}

export function hover(entry: Element): void {
  entry.dispatchEvent(new MouseEvent('mouseenter'))
}

export function escapeKey(): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
  document.dispatchEvent(event)
  return event
}

/** Press Escape and wait for the menu to react. */
export async function closeWithEscape(): Promise<void> {
  escapeKey()
  await settle(2)
}

/** Send a key to the focused element (or the document body) and wait for the menu to react. */
export async function sendKey(key: string): Promise<void> {
  ;(document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
  await settle(2)
}
