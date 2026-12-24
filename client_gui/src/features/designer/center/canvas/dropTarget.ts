// Where a card drag of the Canvas can put the cards besides a place on it: a subflow card, a subflow's row in the project
// tree, or (out to the main Canvas) the Flow's name in its tab while a subflow is open. Those elements say so themselves
// (`data-subflow-drop`: the subflow's node key, empty for the main Canvas; `data-subflow-flow`: the Flow of a tree row), so
// the Canvas knows no other part of the screen. The one under the pointer shows whether it takes the cards
// (`data-drop-state`: `ok` / `no`).

export interface DropTarget {
  readonly element: HTMLElement
  /** The subflow the cards would go into, or null: out to the main Canvas. */
  readonly subflow: string | null
  readonly ok: boolean
}

export interface DropTargetScope {
  readonly flowId: string
  /** The subflow whose inside is shown, or null. */
  readonly shown: string | null
  /** The dragged cards: one lies over whatever is under the pointer. */
  readonly dragged: ReadonlySet<string>
  canDrop(subflow: string | null): boolean
}

function pointOf(event: MouseEvent | TouchEvent | undefined): { x: number; y: number } | null {
  const at = event && 'changedTouches' in event ? event.changedTouches[0] : event as MouseEvent | undefined
  return at && Number.isFinite(at.clientX) && Number.isFinite(at.clientY) ? { x: at.clientX, y: at.clientY } : null
}

/** The place under the pointer that takes cards, or null (the Canvas itself, or the Canvas already shown). */
function placeAt(event: MouseEvent | TouchEvent | undefined, scope: DropTargetScope): Omit<DropTarget, 'ok'> | null {
  const point = pointOf(event)
  if (!point || typeof document.elementsFromPoint !== 'function') return null
  for (const under of document.elementsFromPoint(point.x, point.y)) {
    const element = under.closest<HTMLElement>('[data-subflow-drop]')
    if (!element) continue
    const subflow = element.dataset.subflowDrop || null
    if (subflow !== null && scope.dragged.has(subflow)) continue
    const elsewhere = element.dataset.subflowFlow !== undefined && element.dataset.subflowFlow !== scope.flowId
    return elsewhere || subflow === scope.shown ? null : { element, subflow }
  }
  return null
}

/** Follows one drag: at most one place is marked at a time. */
export function createDropTracker() {
  let current: DropTarget | null = null
  function clear() {
    if (current) delete current.element.dataset.dropState
    current = null
  }
  return {
    clear,
    follow(event: MouseEvent | TouchEvent | undefined, scope: DropTargetScope): DropTarget | null {
      const place = placeAt(event, scope)
      if (place && place.element === current?.element) return current
      clear()
      if (!place) return null
      current = { ...place, ok: scope.canDrop(place.subflow) }
      current.element.dataset.dropState = current.ok ? 'ok' : 'no'
      return current
    },
  }
}
