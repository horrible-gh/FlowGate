// Pointer drags for resize handles and title bars: the press lands on the handle, the move and the release on the document.

export interface Point {
  x?: number
  y?: number
}

/** Press a mouse button on `target`. Returns the event so a test can see whether it was cancelled. */
export function press(target: Element, at: Point = {}, button = 0): MouseEvent {
  const event = new MouseEvent('mousedown', { bubbles: true, cancelable: true, button, clientX: at.x ?? 0, clientY: at.y ?? 0 })
  target.dispatchEvent(event)
  return event
}

/** Move the pointer to `at` while a button is held. */
export function moveTo(at: Point = {}): void {
  document.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: at.x ?? 0, clientY: at.y ?? 0 }))
}

/** Let go of the mouse button. */
export function release(): void {
  document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
}

/** Press on `target` at `from`, move to `to` and release. */
export function drag(target: Element, from: Point, to: Point, button = 0): void {
  press(target, from, button)
  moveTo(to)
  release()
}
