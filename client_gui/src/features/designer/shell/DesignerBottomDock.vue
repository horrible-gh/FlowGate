<template>
  <!-- Final container for the bottom Dock. Lives inside the CenterColumn, so it is only ever
       as wide as the Center. the earlier change (v7): the Inspector on the left and the
       Minimap on the right, 7: 3. the real Minimap of the active Flow.
       with no work target the Inspector keeps only its frame and the
       Minimap stays on screen dimmed and unavailable (confirmed initial-state design).
       the Inspector gets the selection context and its
       Host intents are passed up unchanged — the Dock knows no Inspector feature.
       so is the card title save the Center column gives (the Inspector header's).
       and the session's run lock of any Flow (the work plan windows').
       and the session's latest node run of any shown card (a WP card's plan window). -->
  <section
    class="designer-bottom-dock"
    data-test="designer-bottom-dock"
    :style="{ height: `${height}px`, gridTemplateColumns: DESIGNER_BOTTOM_DOCK_COLUMNS }"
  >
    <!-- the Inspector (card properties and its tabs) is the Panel area of the Designer font size. -->
    <div class="designer-bottom-main" :style="areaZoomStyle('panel')" data-test="designer-bottom-main">
      <DesignerInspector
        :selection="inspector?.selection() ?? null"
        :unselected="unselected"
        :save-title="inspector?.saveTitle ?? null"
        :flow-writable="inspector?.flowWritable ?? null"
        :flow-run-lock="inspector?.flowRunLock ?? null"
        :card-run="inspector?.cardRun ?? null"
        :card-actions="inspector?.cardActions ?? null"
        :choose-card-action="inspector?.chooseCardAction ?? null"
        @host="inspector?.host($event)"
      />
    </div>
    <aside
      class="designer-bottom-minimap"
      :class="{ 'is-unavailable': unselected }"
      :aria-disabled="unselected ? 'true' : undefined"
      data-test="designer-bottom-minimap"
    >
      <DesignerMiniMap
        :flow-id="minimap.flowId"
        :graph="minimap.graph"
        :viewport="minimap.viewport"
        :canvas-size="minimap.canvasSize"
        :node-sizes="minimap.nodeSizes ?? null"
        :selected-node-id="selectedNode?.id ?? null"
        @viewport-change="emit('minimap-viewport', $event, false)"
        @viewport-commit="emit('minimap-viewport', $event, true)"
      />
    </aside>
  </section>
</template>

<script setup lang="ts">
import type { CanvasSize, CanvasViewport } from '../center/canvasView'
import type { FlowGraph, FlowGraphNode } from '../center/graph/flowGraph'
import DesignerInspector from '../inspector/DesignerInspector.vue'
import DesignerMiniMap from '../minimap/DesignerMiniMap.vue'
import { DESIGNER_BOTTOM_DOCK_COLUMNS } from './designerLayout'
import { areaZoomStyle } from '@/core/display/fontScale'

/** what the Minimap draws — the active Flow's ready Graph and Canvas view. */
interface BottomDockMiniMap {
  flowId: string | null
  graph: FlowGraph | null
  viewport: CanvasViewport | null
  canvasSize: CanvasSize | null
  /** the cards' measured sizes (absent / null: the card size). */
  nodeSizes?: Readonly<Record<string, { readonly width: number; readonly height: number }>> | null
}

withDefaults(
  defineProps<{
    /** bottomHeight from the Shell's layout state. */
    height: number
    /** The selected Node of the active Flow (Center session), or null. */
    selectedNode: FlowGraphNode | null
    /** No work target yet. */
    unselected?: boolean
    /** the Minimap's input (nothing to draw when omitted). */
    minimap?: BottomDockMiniMap
  }>(),
  { unselected: false, minimap: () => ({ flowId: null, graph: null, viewport: null, canvasSize: null }) },
)
// the Center column provides the Inspector's selection context and the place
// its Host intents go (inspector/inspectorHost.ts, which the Shell does not import — structure.0025),
// so the Dock's props and events stay as they are. Null when the Dock is mounted without it.
import { inject } from 'vue'
import type { DesignerCenterSession } from '../center/designerCenterSession'
import type { FlowGraphSelection } from '../center/graph/flowGraph'
interface BottomDockInspector {
  readonly selection: () => FlowGraphSelection | null
  /** the last request to show one card's Inspector tab (its 'merge · conflict'), or null. */
  readonly host: (intent: { readonly kind: string; readonly nodeId?: string; readonly tool?: string }) => void
  /** the card title save (the session's, for the Flow and card given); null = none. */
  readonly saveTitle?: DesignerCenterSession['saveNodeTitle'] | null
  /** whether a write to the Flow may go now (the session's archive answer); null = none. */
  readonly flowWritable?: ((flowId: string) => boolean | Promise<boolean>) | null
  /** any open Flow's run lock now (the session's run marks), for the work plan windows. */
  readonly flowRunLock?: ((flowId: string) => 'run' | 'unknown' | 'archived' | null) | null
  /** any shown card's latest node run (the session's), for a WP card's plan window. */
  readonly cardRun?:
    | ((flowId: string, nodeKey: string) => {
        readonly status: string | null
        readonly resultDocId: string | null
        readonly runningExecutionCount: number
        readonly lineDocId: string | null
      } | null)
    | null
  /** the card's Discard… / Undo discard items (the Canvas card menu's), and choosing one. */
  readonly cardActions?: ((flowId: string, nodeKey: string) => readonly { readonly key: 'hold_set' | 'hold_release' | 'time_machine' | 'discard' | 'discard_cancel'; readonly disabled: boolean; readonly reason: string | null }[]) | null
  readonly chooseCardAction?: ((flowId: string, nodeKey: string, key: 'discard' | 'discard_cancel') => void) | null
}
const inspector = inject<BottomDockInspector | null>(Symbol.for('flowgate.designer.bottomDockInspector'), null)

// the Minimap moved the shown area (`commit`: the press ended).
const emit = defineEmits<{ 'minimap-viewport': [viewport: CanvasViewport, commit: boolean] }>()
</script>

<style scoped>
.designer-bottom-dock {
  display: grid;
  flex: none;
  grid-template-rows: minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  border-top: 1px solid var(--fg2-line-strong);
  background: var(--fg2-panel);
}

/* The Inspector takes the left grid cell (7 of 7 : 3). */
.designer-bottom-main {
  display: grid;
  grid-template-rows: minmax(0, 1fr);
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.designer-bottom-minimap {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  border-left: 1px solid var(--fg2-line);
}

.designer-bottom-minimap.is-unavailable {
  opacity: 0.46;
  filter: saturate(0.55);
  pointer-events: none;
  user-select: none;
}
</style>
