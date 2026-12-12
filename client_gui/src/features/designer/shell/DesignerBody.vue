<template>
  <!-- Horizontal axis of the Designer: Left ↔ Center ↔ Right (0003-D §3.7.2). Left / Right
       get fixed widths from the layout state; the Center takes everything left over, down to
       its minimum. Narrower than that, only the Body scrolls sideways — columns never
       overlap. the earlier change: a resize handle sits on each Left / Right ↔ Center line
       while that Dock is expanded; dragging it asks the Shell for a new Dock width.
       The widths passed in are the ones the person chose. When the Body is
       too narrow for them and the Center minimum, the expanded Docks are drawn smaller here
       (fitDockWidths) and the chosen widths are left alone; a wider Body shows them again. -->
  <div
    ref="bodyRef"
    class="designer-body"
    data-test="designer-body"
    :data-left-width="fitted.left"
    :data-right-width="fitted.right"
    :style="columns"
  >
    <slot name="left" />
    <DesignerResizeHandle
      v-if="leftResizable"
      class="designer-body-resize is-left"
      axis="x"
      :size="fitted.left"
      :grow="1"
      data-test="designer-left-resize"
      @resize="emit('resize-left', $event, bodyWidth())"
      @resize-end="emit('resize-end')"
    />
    <slot name="center" />
    <DesignerResizeHandle
      v-if="rightResizable"
      class="designer-body-resize is-right"
      axis="x"
      :size="fitted.right"
      :grow="-1"
      data-test="designer-right-resize"
      @resize="emit('resize-right', $event, bodyWidth())"
      @resize-end="emit('resize-end')"
    />
    <slot name="right" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { uiZoom, zoomOf } from '@/core/display/fontScale'
import DesignerResizeHandle from './DesignerResizeHandle.vue'
import { DESIGNER_CENTER_MIN_WIDTH, fitDockWidths, type DesignerFitKeep } from './designerLayout'

const props = withDefaults(
  defineProps<{
    /** Current left column width (expanded width or rail). */
    leftWidth: number
    /** Current right column width (expanded width or rail). */
    rightWidth: number
    /** The left Dock is expanded, so its width can be dragged. */
    leftResizable?: boolean
    /** The right Dock is expanded, so its width can be dragged. */
    rightResizable?: boolean
    /** The Dock dragged last keeps its width when the Body is too narrow. */
    fitKeep?: DesignerFitKeep
  }>(),
  { leftResizable: false, rightResizable: false, fitKeep: null },
)

// Each drag step carries the Body's own width, which the Shell's clamp keeps the Center's room in.
const emit = defineEmits<{
  'resize-left': [width: number, bodyWidth: number]
  'resize-right': [width: number, bodyWidth: number]
  /** A left / right handle was let go. */
  'resize-end': []
}>()

const bodyRef = ref<HTMLElement | null>(null)

// F160-6: the Body's own width in whole px, rounded down. clientWidth rounds the layout width to the nearest px — at
// All 150% a 1600px window lays the Body out about 1066.67 px wide, read as 1067 — and Docks fitted to that ran past the
// Body by under a px, which still drew a sideways scrollbar. The layout width (viewport px ÷ the zoom it is drawn at,
// as zoomOf documents) rounded down is what the grid's columns really fit in; the drag clamp gets the same width.
// Without a layout box (0 wide) clientWidth stands as before.
function bodyWidth(): number {
  const el = bodyRef.value
  if (!el) return 0
  const client = el.clientWidth
  const exact = el.getBoundingClientRect().width / zoomOf(el)
  return exact > 0 ? Math.min(client, Math.floor(exact + 0.01)) : client
}

// The Body's own width, followed while the window changes size. 0 until it is
// measured (and where there is no layout), which draws the chosen widths as they are.
const measuredWidth = ref(0)
let resizeObserver: ResizeObserver | null = null

function measure(): void {
  measuredWidth.value = bodyWidth()
}

onMounted(() => {
  measure()
  if (typeof ResizeObserver !== 'undefined' && bodyRef.value) {
    resizeObserver = new ResizeObserver(measure)
    resizeObserver.observe(bodyRef.value)
  }
})

// F160-6: All (the Designer font size) zooms the Designer root, so the Body's own px — the px its columns and the
// Center minimum are laid out in — change with it (1600 → about 1067 at 150% in a 1600px window) while its width on
// screen stays the same, which a ResizeObserver need not report. The saved All can also arrive after the first measure
// (it is read when the Designer opens). Without measuring again here the docks stayed fitted to the 100% width and,
// wider than the defaults, overran the Body (a sideways scrollbar under the toolbar).
watch(uiZoom, measure, { flush: 'post' })

onBeforeUnmount(() => {
  resizeObserver?.disconnect?.()
  resizeObserver = null
})

const fitted = computed(() =>
  fitDockWidths(props.leftWidth, props.rightWidth, props.leftResizable, props.rightResizable, measuredWidth.value, props.fitKeep),
)

const columns = computed(() => ({
  gridTemplateColumns: `${fitted.value.left}px minmax(${DESIGNER_CENTER_MIN_WIDTH}px, 1fr) ${fitted.value.right}px`,
}))
</script>

<style scoped>
.designer-body {
  position: relative;
  display: grid;
  grid-template-rows: minmax(0, 1fr);
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow-x: auto;
  overflow-y: hidden;
}

/* Out of the grid flow: an absolutely placed grid child takes its Dock's column as its box, so
   the handle straddles that column's inner edge and scrolls with the columns. Both lines are
   given: for an absolutely placed item an omitted end line is the container's far edge, not
   the next line, so `grid-column: 1` alone would span the whole Body and put the left handle
   on the Body's right edge. */
.designer-body > .designer-body-resize {
  position: absolute;
  grid-row: 1;
  top: 0;
  bottom: 0;
}

.designer-body > .designer-body-resize.is-left {
  grid-column: 1 / 2;
  right: calc(var(--fg2-splitter-size) / -2);
}

.designer-body > .designer-body-resize.is-right {
  grid-column: 3 / 4;
  left: calc(var(--fg2-splitter-size) / -2);
}
</style>
