// The Designer context menu's Canvas side as FlowCanvas.vue injects it (the menu itself lives in contextMenu/).

/** The Designer context menu's Canvas side (contextMenu/attach), provided by the Designer Shell; null elsewhere. */
export interface CanvasContextMenu {
  canvas(
    event: MouseEvent,
    entry: { flowId: string; kind: 'canvas' | 'node' | 'edge'; nodeId?: string; edgeId?: string; canvas?: { x: number; y: number }; fallback?: HTMLElement | null },
  ): boolean
  guardCanvas(element: HTMLElement): () => void
}
