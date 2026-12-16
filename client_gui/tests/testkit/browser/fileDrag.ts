// Drag events that carry files, dispatched the way a browser does while a file is dragged over the page.

export interface DragRecord {
  /** The dispatched event; `defaultPrevented` tells whether the page took the drag. */
  event: Event
  /** The data transfer the page saw. `dropEffect` is what the page set during the drag. */
  transfer: { types: string[]; files: File[]; dropEffect: string }
}

export interface FileDrag {
  dragenter: (files?: File[], types?: string[]) => DragRecord
  dragover: (files?: File[], types?: string[]) => DragRecord
  dragleave: (files?: File[], types?: string[]) => DragRecord
  drop: (files?: File[], types?: string[]) => DragRecord
}

/** Dispatch drag events on `target` (default: the document body). `types` defaults to `['Files']`, a drag of files. */
export function fileDrag(target: EventTarget = document.body): FileDrag {
  const fire = (type: string, files: File[] = [], types: string[] = ['Files']): DragRecord => {
    const transfer = { types, files, dropEffect: 'none' }
    const event = new Event(type, { bubbles: true, cancelable: true })
    Object.assign(event, { dataTransfer: transfer })
    target.dispatchEvent(event)
    return { event, transfer }
  }
  return {
    dragenter: (files, types) => fire('dragenter', files, types),
    dragover: (files, types) => fire('dragover', files, types),
    dragleave: (files, types) => fire('dragleave', files, types),
    drop: (files, types) => fire('drop', files, types),
  }
}
