<template>
  <!-- Orthogonal lines share side-centre ports and run below the cards. -->
  <g
    class="flow-edge"
    :class="{
      'flow-edge-editable': editable,
      'flow-edge-issue': issue,
      'flow-edge-progressed': showProgressed && !showRunning,
      'flow-edge-running': showRunning,
      'flow-edge-pending': !showProgressed && !showRunning,
      'is-selected': selected,
      'has-line-color': !!lineColor,
    }"
    :style="lineColor ? { '--flow-edge-line': lineColor } : undefined"
    data-test="designer-canvas-edge"
    :data-edge-id="id"
    :data-line-no="lineNo ?? undefined"
    data-route="ready"
    :data-edge-class="edgeClass ?? ''"
    :data-progress="showRunning ? 'running' : showProgressed ? 'progressed' : 'pending'"
    :data-protected="protectedTarget ? 'true' : 'false'"
    :data-selected="selected ? 'true' : 'false'"
    :data-deletable="deletable ? 'true' : 'false'"
    :data-source-side="anchors.sourcePosition"
    :data-target-side="anchors.targetPosition"
  >
    <title v-if="issue && issueText">{{ issueText }}</title>
    <path class="flow-edge-hit" :d="path" data-test="designer-canvas-edge-hit" />
    <!-- a line arrow's segments shared with its sibling arrows (the trunk under a branching card, the lane into a
         join card) are drawn neutral; only its own segments carry the line color. -->
    <path v-if="split?.shared" class="flow-edge-shared" :d="split.shared" data-test="designer-canvas-edge-shared" />
    <path class="flow-edge-path" :d="split ? split.own : path" data-test="designer-canvas-edge-path" />
    <path v-if="routedEdge?.drawArrow !== false" class="flow-edge-arrow" :class="{ 'is-shared': split && lastShared }" :d="arrow" data-test="designer-canvas-edge-arrow" />
    <g
      v-if="path && selected && deletable"
      class="flow-edge-remove"
      role="button"
      :aria-label="t('gui.designer.center.edge.remove')"
      :transform="`translate(${middle.x},${middle.y})`"
      data-test="designer-canvas-edge-remove"
      @click.stop="emit('remove')"
      @dblclick.stop
    >
      <title>{{ t('gui.designer.center.edge.remove') }}</title>
      <circle r="9" />
      <path d="M-3.5,-3.5 L3.5,3.5 M3.5,-3.5 L-3.5,3.5" />
    </g>
    <g
      v-else-if="path && selected && (progressed || protectedTarget)"
      class="flow-edge-locked"
      :transform="`translate(${middle.x},${middle.y})`"
      data-test="designer-canvas-edge-locked"
    >
      <title>{{ t('gui.designer.center.edge.locked') }}</title>
      <circle r="9" />
      <path d="M-3.5,-0.5 h7 v5 h-7 z M-2,-0.5 v-2 a2,2 0 0 1 4,0 v2" />
    </g>
  </g>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Position, type GraphNode } from '@vue-flow/core'
import { routeEdge, routeDrawing, splitDrawing, type RoutedEdge } from './edgeRouting'
import { nodeRect, type EdgeAnchors } from './edgeGeometry'

const props = withDefaults(
  defineProps<{
    id: string
    sourceX: number
    sourceY: number
    targetX: number
    targetY: number
    sourcePosition?: Position
    targetPosition?: Position
    /** The two Nodes as Vue Flow holds them (live position / size); the sides come from them. */
    sourceNode?: GraphNode | null
    targetNode?: GraphNode | null
    edgeClass?: string | null
    editable?: boolean
    issue?: boolean
    /** What the last validation reported on this Edge (hover text). */
    issueText?: string
    routedEdge?: RoutedEdge
    /** Target state controls colour; progressed retains its deletion/lock meaning. */
    targetState?: string | null
    progressed?: boolean
    selected?: boolean
    deletable?: boolean
    /** a line into a done / open / review node (never removed). */
    protectedTarget?: boolean
    /** a line into a node the work is going through now. */
    running?: boolean
    /** the target card is discarded: never waited for, so the line never flows into it. */
    targetDiscarded?: boolean
    /**
     * the color of the line the arrow carries (line 2 on), and its number; null for line 1 and no line. The arrow
     * is drawn in that color and tells its run state by the stroke: faint before, dashed while it runs, bold once run.
     */
    lineColor?: string | null
    lineNo?: number | null
  }>(),
  {
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    sourceNode: null,
    targetNode: null,
    edgeClass: null,
    editable: false,
    issue: false,
    issueText: '',
    progressed: false,
    selected: false,
    deletable: false,
    protectedTarget: false,
    running: false,
    targetDiscarded: false,
    lineColor: null,
    lineNo: null,
  },
)

const emit = defineEmits<{
  /** The remove button of a selected, deletable Edge was clicked. */
  remove: []
}>()

const { t } = useI18n()
const showProgressed = computed(() => props.targetState != null ? props.targetState === 'done' : props.progressed)
const showRunning = computed(() => !props.targetDiscarded
  && (props.running || ['in_progress', 'review'].includes(props.targetState ?? '')))

const ARROW_LENGTH = 9
const ARROW_HALF_WIDTH = 5

// Unit vector the arrow points along: into the target Node through its anchor side.
const ARROW_DIRECTION: Record<Position, [number, number]> = {
  [Position.Left]: [1, 0],
  [Position.Right]: [-1, 0],
  [Position.Top]: [0, 1],
  [Position.Bottom]: [0, -1],
}

const route = computed(() => props.routedEdge ?? (
  props.sourceNode && props.targetNode
    ? routeEdge(nodeRect(props.sourceNode), nodeRect(props.targetNode))
    : null
))
const anchors = computed<EdgeAnchors>(() => route.value?.anchors ?? {
  sourceX: props.sourceX, sourceY: props.sourceY, sourcePosition: props.sourcePosition,
  targetX: props.targetX, targetY: props.targetY, targetPosition: props.targetPosition,
})

// The curve stops at the arrow's base so the line never pokes through the arrow tip.
const lineEnd = computed(() => {
  const [dx, dy] = ARROW_DIRECTION[anchors.value.targetPosition]
  return { x: anchors.value.targetX - dx * ARROW_LENGTH, y: anchors.value.targetY - dy * ARROW_LENGTH }
})

const routed = computed(() => {
  if (route.value) return routeDrawing(route.value, ARROW_LENGTH)
  const a = anchors.value
  const horizontal = a.targetPosition === Position.Left || a.targetPosition === Position.Right
  const trunk = horizontal ? (a.sourceX + a.targetX) / 2 : (a.sourceY + a.targetY) / 2
  return routeDrawing({ anchors: a, points: [
    { x: a.sourceX, y: a.sourceY },
    horizontal ? { x: trunk, y: a.sourceY } : { x: a.sourceX, y: trunk },
    horizontal ? { x: trunk, y: a.targetY } : { x: a.targetX, y: trunk },
    { x: a.targetX, y: a.targetY },
  ] }, ARROW_LENGTH)
})
const path = computed(() => routed.value.path)
/** a line arrow that shares segments with its siblings, drawn in two parts; null otherwise (one path as before). */
const split = computed(() => {
  const route = props.routedEdge
  if (!props.lineColor || !route?.shared?.some(Boolean) || route.shared.every(Boolean)) return null
  return splitDrawing(route, ARROW_LENGTH)
})
/** The segment into the target is shared (several lines into one join card): the arrow tip stays neutral too. */
const lastShared = computed(() => props.routedEdge?.shared?.[props.routedEdge.shared.length - 1] === true)
const middle = computed(() => routed.value.middle)

const arrow = computed(() => {
  const { targetX, targetY, targetPosition } = anchors.value
  const [dx, dy] = ARROW_DIRECTION[targetPosition]
  const { x, y } = lineEnd.value
  const [px, py] = [-dy * ARROW_HALF_WIDTH, dx * ARROW_HALF_WIDTH]
  return `M${targetX},${targetY} L${x + px},${y + py} L${x - px},${y - py} Z`
})
</script>

<style scoped>
/* Keep the line and arrow opaque and scaled together by the Canvas viewport. */
.flow-edge-path {
  fill: none;
  stroke: var(--fg2-muted);
  stroke-width: 2;
}

.flow-edge-arrow {
  fill: var(--fg2-muted);
  stroke: none;
}

/* not yet taken — the neutral line above; already taken — bright, thicker. */
.flow-edge-progressed .flow-edge-path {
  stroke: var(--fg2-status-success-fg);
  stroke-width: 2.2;
}

.flow-edge-progressed .flow-edge-arrow {
  fill: var(--fg2-status-success-fg);
}

/* running — the info colour, dashed, moving toward the target. */
.flow-edge-running .flow-edge-path {
  stroke: var(--fg2-status-info-fg);
  stroke-width: 2.2;
  stroke-dasharray: 7 5;
  animation: flow-edge-run 0.9s linear infinite;
}

.flow-edge-running .flow-edge-arrow,
.flow-edge-running:hover .flow-edge-arrow {
  fill: var(--fg2-status-info-fg);
}

.flow-edge-running:hover .flow-edge-path {
  stroke: var(--fg2-status-info-fg);
}

@keyframes flow-edge-run {
  to {
    stroke-dashoffset: -12;
  }
}

@media (prefers-reduced-motion: reduce) {
  .flow-edge-running .flow-edge-path {
    animation: none;
  }
}

.flow-edge-hit {
  fill: none;
  stroke: transparent;
  stroke-width: 14;
  cursor: pointer;
}

.flow-edge-issue .flow-edge-path {
  stroke: #ff9d51;
}

.flow-edge-issue .flow-edge-arrow {
  fill: #ff9d51;
}

.flow-edge:hover .flow-edge-path {
  stroke: var(--fg2-control-fg);
}

.flow-edge:hover .flow-edge-arrow {
  fill: var(--fg2-control-fg);
}

.flow-edge-progressed:hover .flow-edge-path {
  stroke: var(--fg2-status-success-fg);
}

.flow-edge-progressed:hover .flow-edge-arrow {
  fill: var(--fg2-status-success-fg);
}

/* The selected Edge: a focus-coloured halo under its line, whatever its progress. */
.flow-edge.is-selected .flow-edge-hit {
  stroke: color-mix(in srgb, var(--fg2-focus) 28%, transparent);
  stroke-width: 8;
}

.flow-edge.is-selected:not(.flow-edge-progressed):not(.flow-edge-running):not(.flow-edge-issue):not(.has-line-color) .flow-edge-path {
  stroke: var(--fg2-focus);
}

.flow-edge.is-selected:not(.flow-edge-progressed):not(.flow-edge-running):not(.flow-edge-issue):not(.has-line-color) .flow-edge-arrow {
  fill: var(--fg2-focus);
}

/* an arrow of line 2 on is drawn in its line's color only; the stroke tells the run state — before the run thin
   and faint, while it runs the same dashed flow as line 1, once run bold. Hover and selection light it fully; a problem
   arrow stays orange (the rules below come last). */
.flow-edge.has-line-color .flow-edge-path {
  stroke: var(--flow-edge-line);
  stroke-width: 1.6;
  stroke-opacity: 0.4;
}

.flow-edge.has-line-color .flow-edge-arrow {
  fill: var(--flow-edge-line);
  fill-opacity: 0.4;
}

.flow-edge.has-line-color.flow-edge-running .flow-edge-path {
  stroke-width: 2.2;
  stroke-opacity: 1;
}

.flow-edge.has-line-color.flow-edge-progressed .flow-edge-path {
  stroke-width: 2.8;
  stroke-opacity: 1;
}

.flow-edge.has-line-color.flow-edge-running .flow-edge-arrow,
.flow-edge.has-line-color.flow-edge-progressed .flow-edge-arrow,
.flow-edge.has-line-color:hover .flow-edge-arrow,
.flow-edge.has-line-color.is-selected .flow-edge-arrow {
  fill: var(--flow-edge-line);
  fill-opacity: 1;
}

.flow-edge.has-line-color:hover .flow-edge-path,
.flow-edge.has-line-color.is-selected .flow-edge-path {
  stroke: var(--flow-edge-line);
  stroke-opacity: 1;
}

.flow-edge.has-line-color.flow-edge-issue .flow-edge-path {
  stroke: #ff9d51;
  stroke-width: 2.2;
  stroke-opacity: 1;
}

.flow-edge.has-line-color.flow-edge-issue .flow-edge-arrow {
  fill: #ff9d51;
  fill-opacity: 1;
}

/* the shared trunk / lane of line arrows — one neutral line, whichever lines run on it. */
.flow-edge-shared {
  fill: none;
  stroke: #5d6f86;
  stroke-width: 2;
  pointer-events: none;
}

.flow-edge.has-line-color .flow-edge-arrow.is-shared {
  fill: #5d6f86;
  fill-opacity: 1;
}

.flow-edge-remove,
.flow-edge-locked {
  pointer-events: all;
}

.flow-edge-remove {
  cursor: pointer;
}

.flow-edge-remove circle {
  fill: #2a1520;
  stroke: var(--fg2-status-danger-fg);
  stroke-width: 1.4;
}

.flow-edge-remove path {
  fill: none;
  stroke: var(--fg2-status-danger-fg);
  stroke-width: 1.8;
  stroke-linecap: round;
}

.flow-edge-remove:hover circle {
  fill: #3a1a28;
}

.flow-edge-locked {
  cursor: not-allowed;
}

.flow-edge-locked circle {
  fill: #0d1a2c;
  stroke: var(--fg2-line-strong);
  stroke-width: 1.4;
}

.flow-edge-locked path {
  fill: none;
  stroke: var(--fg2-muted);
  stroke-width: 1.3;
  stroke-linejoin: round;
}

/* FlowGate theme (theme.css): a line not yet taken steps back behind the cards; the state colours stay the tokens'. */
:where(:root[data-flowgate-theme]) .flow-edge-pending:not(:where(.flow-edge-issue, .has-line-color, .is-selected, :hover)) .flow-edge-path { stroke: color-mix(in srgb, var(--fg2-muted) 60%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge-pending:not(:where(.flow-edge-issue, .has-line-color, .is-selected, :hover)) .flow-edge-arrow { fill: color-mix(in srgb, var(--fg2-muted) 60%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge.flow-edge-issue .flow-edge-path { stroke: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .flow-edge.flow-edge-issue .flow-edge-arrow { fill: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .flow-edge.has-line-color.flow-edge-issue .flow-edge-path { stroke: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .flow-edge.has-line-color.flow-edge-issue .flow-edge-arrow { fill: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .flow-edge-shared { stroke: color-mix(in srgb, var(--fg2-muted) 60%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge.has-line-color .flow-edge-arrow.is-shared { fill: color-mix(in srgb, var(--fg2-muted) 60%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge-remove circle { fill: color-mix(in srgb, var(--fg2-status-danger-fg) 14%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge-remove:hover circle { fill: color-mix(in srgb, var(--fg2-status-danger-fg) 24%, var(--fg2-bg)); }
:where(:root[data-flowgate-theme]) .flow-edge-locked circle { fill: var(--fg2-panel); }
</style>
