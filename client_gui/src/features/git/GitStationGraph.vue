<template>
  <section class="graph" :aria-label="word('graph')" data-test="station-graph">
    <div class="graph-bar" :class="{ 'has-sync': $slots.sync }">
      <slot name="start" />
      <div class="graph-modes" role="group" :aria-label="word('graph')">
        <button v-for="item in MODES" :key="item" type="button" :aria-pressed="mode === item" :data-mode="item" @click="mode = item">{{ word(`mode_${item}`) }}</button>
      </div>
      <span v-if="history && history.base.ahead !== null" class="graph-count" data-test="base-ahead">↑{{ history.base.ahead }}</span>
      <span v-if="history && history.base.behind !== null" class="graph-count" data-test="base-behind">↓{{ history.base.behind }}</span>
      <div v-if="$slots.sync" class="graph-sync"><slot name="sync" /></div>
      <span class="graph-space" />
      <button type="button" class="graph-icon" :disabled="refreshing" :title="word('refresh')" :aria-label="word('refresh')" data-test="graph-refresh" @click="emit('refresh')"><GitIcon name="refresh" /></button>
      <slot name="end" />
    </div>
    <slot name="band" />
    <p v-if="error" class="graph-note is-error" role="alert">{{ error }} <button type="button" class="graph-icon" :title="word('refresh')" :aria-label="word('refresh')" data-test="graph-retry" @click="emit('retry')"><GitIcon name="refresh" /></button></p>
    <p v-if="!history && !error" class="graph-note" role="status">{{ word('loading') }}</p>
    <div v-if="history" ref="scroller" class="graph-scroll" data-test="graph-scroll" @scroll="measure">
      <div class="graph-rows" role="list" :style="{ height: `${graph.rows.length * ROW}px` }">
        <div
          v-for="{ row, index, fit, rest, restStates } in visible"
          :key="row.commit.sha"
          class="graph-row"
          :class="{ 'is-picked': index === pickedRow, 'is-child': row.child, 'is-end': !!endsAt.get(index), 'is-tight': fit.tight }"
          role="listitem"
          :data-sha="row.commit.sha"
          :style="{ top: `${index * ROW}px`, height: `${ROW}px` }"
          @click="pickRow(row)"
        >
          <svg class="graph-lines" :width="laneSpace(row, fit.tight)" :height="ROW" fill="none" stroke-width="2" aria-hidden="true">
            <path v-for="(line, at) in row.lines" :key="at" :d="pathOf(line)" :stroke="colorOf(line.color)" />
            <circle :cx="laneX(row.lane)" :cy="ROW / 2" :r="row.commit.kind === 'internal_merge' ? 3 : 4.5" :fill="row.commit.landedBy || row.lane === 0 ? colorOf(row.lane) : 'var(--fg2-panel)'" :stroke="colorOf(row.lane)" />
          </svg>
          <button
            v-if="row.expandable"
            type="button"
            class="graph-open"
            :aria-expanded="row.expanded"
            :title="word(row.expanded ? 'collapse' : 'expand')"
            :aria-label="word(row.expanded ? 'collapse' : 'expand')"
            @click.stop="toggle(row)"
          >{{ row.expanded ? '▾' : '▸' }}</button>
          <span v-else-if="mode === 'flow'" class="graph-open" aria-hidden="true" />
          <span v-if="row.state" class="graph-state" role="img" :style="{ color: STATE_COLORS[row.state] }" :title="word(`state.${row.state}`)" :aria-label="word(`state.${row.state}`)"><GitIcon :name="row.state" /></span>
          <span v-for="end in endsAt.get(index)" :key="end" class="graph-end" :data-end="end" :title="word(end)">{{ word(end) }}</span>
          <button v-for="label in row.labels.slice(0, fit.labels)" :key="`${label.kind}:${label.name}`" type="button" class="graph-label" :class="`is-${label.kind}`" :title="label.name" @click.stop="pickLabel(label, $event.currentTarget as HTMLElement)">
            <span v-for="state in statesOf(label)" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="13" /></span>
            <span class="graph-label-text">{{ label.text }}</span>
          </button>
          <span v-if="rest.length" class="graph-more" :title="rest.map(withStates).join('\n')">
            <span>+{{ rest.length }}</span>
            <span v-if="restStates.length" class="graph-more-states" :style="{ gridTemplateColumns: `repeat(${Math.ceil(restStates.length / 2)}, auto)` }">
              <span v-for="state in restStates" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="13" /></span>
            </span>
          </span>
          <button type="button" class="graph-title" :aria-current="index === pickedRow || undefined" :title="titleOf(row)">{{ titleOf(row) }}</button>
          <span v-if="row.unpushed" class="graph-up" role="img" :title="word('unpushed')" :aria-label="word('unpushed')">↑</span>
          <span v-if="fit.author" class="graph-author" :title="row.commit.author">{{ row.commit.author }}</span>
          <time class="graph-time" :datetime="row.commit.committedAt ?? undefined">{{ timeOf(row.commit.committedAt) }}</time>
        </div>
      </div>
      <p v-if="loadingMore" class="graph-note" role="status">{{ word('loading') }}</p>
    </div>
  </section>
</template>

<script setup lang="ts">
// The Git station's middle column: the project's commit history as a graph. The window reads the history and hands it
// in; this part folds it, draws the rows near the visible ones and asks for the next page near the end.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon from './GitIcon.vue'
import { buildGraph, fitRow, flowTitle, pickedSha, STATE_COLORS, type GraphLabel, type GraphLine, type GraphMode, type GraphRow, type RowFit, type StationGraph, type StationPick } from './stationGraph'
import { isMerging, type MergeEnds } from './stationBranches'
import { FLOW_STATES, type StationFlowState, type StationHistory, type StationMerge } from './stationWire'

const props = defineProps<{
  history: StationHistory | null
  pick: StationPick | null
  merges: readonly StationMerge[]
  /** The branches of the merge being set up; null while none is. */
  ends: MergeEnds | null
  /** The first page is being read. */
  refreshing: boolean
  loadingMore: boolean
  error: string
}>()
const emit = defineEmits<{
  refresh: []
  more: []
  /** Read again what failed. */
  retry: []
  /** An opened merge holds a commit that has not been read yet. */
  need: [sha: string]
  pick: [pick: StationPick]
  /** A branch's label was pressed. */
  menu: [name: string, remote: boolean, label: HTMLElement]
}>()

const MODES: readonly GraphMode[] = ['flow', 'all']
const ROW = 34
const LANE = 14
/** Rows drawn beyond the visible ones, on each side. */
const AROUND = 12
/** The next page is asked for this many rows before the end. */
const AHEAD = 20
const MAX_LABELS = 3
/** Rows share one line column up to this many lanes; a row with more takes its own width. */
const SHARED_LANES = 6
/** The author is left out of a graph up to this wide. */
const NO_AUTHOR = 480
/** The most each part of a row takes, by the styles below; `open` is the touch size. */
const PART = { gap: 6, sides: 14, open: 32, state: 15, labelState: 17, labelSides: 14, label: 64, flowLabel: 150, title: 80, up: 12, author: 84, time: 88 }
/** A row closes its gaps when less than this is left of the title. */
const TITLE_LEAST = 40
const COLORS = ['blue', 'cyan', 'orange', 'purple', 'yellow', 'violet', 'status-danger-fg']

const { t, locale } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const mode = ref<GraphMode>('flow')
const opened = ref<ReadonlySet<string>>(new Set())
const scroller = ref<HTMLElement | null>(null)
const top = ref(0)
const height = ref(0)
/** 0 until it is measured. */
const width = ref(0)

const graph = computed((): StationGraph => (props.history ? buildGraph(props.history, mode.value, opened.value) : { rows: [], lanes: 1, rowOf: () => -1 }))
const pickedRow = computed(() => {
  const sha = props.history && pickedSha(props.history, props.pick)
  return sha ? graph.value.rowOf(sha) : -1
})
/** The rows of the merge being set up, with what each side is. */
const endsAt = computed(() => {
  const { history, ends } = props
  const rows = new Map<number, Array<'merge_from' | 'merge_into'>>()
  if (!history || !ends) return rows
  for (const [side, name] of [['merge_from', ends.source], ['merge_into', ends.target]] as const) {
    const sha = pickedSha(history, { kind: 'branch', name, remote: false })
    if (sha) rows.set(graph.value.rowOf(sha), [...(rows.get(graph.value.rowOf(sha)) ?? []), side])
  }
  return rows
})
const range = computed(() => {
  const first = Math.min(Math.floor(top.value / ROW), Math.max(0, graph.value.rows.length - 1))
  return { from: Math.max(0, first - AROUND), to: first + Math.ceil(height.value / ROW) + AROUND }
})
const visible = computed(() => graph.value.rows.slice(range.value.from, range.value.to).map((row, at) => {
  const index = range.value.from + at
  const fit = fitOf(row, endsAt.value.get(index) ?? [])
  const rest = row.labels.slice(fit.labels)
  return { row, index, fit, rest, restStates: statesIn(rest) }
}))

function measure(): void {
  top.value = scroller.value?.scrollTop ?? 0
  height.value = scroller.value?.clientHeight ?? 0
  width.value = scroller.value?.clientWidth ?? 0
}
const resized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
watch(scroller, (element) => {
  resized?.disconnect()
  if (element) resized?.observe(element)
  measure()
}, { flush: 'post' })
onBeforeUnmount(() => resized?.disconnect())

const nearEnd = computed(() => (top.value + height.value) / ROW + AHEAD >= graph.value.rows.length)
watch(() => nearEnd.value && !!props.history?.nextCursor && !props.loadingMore && !props.refreshing && !props.error, (wanted) => {
  if (wanted) emit('more')
}, { immediate: true, flush: 'post' })

const laneX = (lane: number): number => 9 + lane * LANE
const laneSpace = (row: GraphRow, own = false): number => laneX((own ? row.width : Math.max(row.width, Math.min(graph.value.lanes, SHARED_LANES))) - 1) + 9
const colorOf = (lane: number): string => `var(--fg2-${lane === 0 ? COLORS[0] : COLORS[1 + ((lane - 1) % (COLORS.length - 1))]})`
function pathOf({ part, from, to }: GraphLine): string {
  const [start, end] = part === 'in' ? [0, ROW / 2] : part === 'out' ? [ROW / 2, ROW] : [0, ROW]
  const middle = (start + end) / 2
  return from === to
    ? `M${laneX(from)} ${start}V${end}`
    : `M${laneX(from)} ${start}C${laneX(from)} ${middle} ${laneX(to)} ${middle} ${laneX(to)} ${end}`
}

const titleOf = (row: GraphRow): string => (row.flow ? flowTitle(row.flow) : row.commit.subject)
const time = computed(() => new Intl.DateTimeFormat(locale.value, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }))
/** Its last space is the only one it can break at: a tight row puts the date above the time of day. */
function timeOf(value: string | null): string {
  const date = new Date(value ?? '')
  return Number.isNaN(date.getTime()) ? '' : time.value.format(date).replace(/ (?=.* )/g, '\u00a0')
}

/** The room a small text takes at most. */
const textRoom = (text: string): number => [...text].reduce((sum, letter) => sum + (letter < '\u1100' ? 7.5 : 11), 0)
/** The room a label needs: a Flow's keeps its whole text, another one may be cut short. */
function labelRoom(label: GraphLabel): number {
  const whole = PART.labelSides + statesOf(label).length * PART.labelState + textRoom(label.text)
  return PART.gap + Math.max(40, Math.min(whole, label.kind === 'flow' ? PART.flowLabel : PART.label))
}
function fitOf(row: GraphRow, ends: ReadonlyArray<'merge_from' | 'merge_into'>): RowFit {
  const drawn = row.labels.slice(0, MAX_LABELS)
  if (!width.value) return { labels: drawn.length, author: true, tight: false }
  const parts = [
    PART.title,
    PART.time,
    ...(mode.value === 'flow' ? [PART.open] : []),
    ...(row.state ? [PART.state] : []),
    ...(row.unpushed ? [PART.up] : []),
    ...ends.map((end) => PART.labelSides + textRoom(word(end))),
  ]
  const used = parts.reduce((sum, part) => sum + PART.gap + part, PART.sides + laneSpace(row))
  return fitRow(width.value - used, width.value > NO_AUTHOR ? PART.gap + PART.author : 0, drawn.map(labelRoom), (shown) => {
    const rest = row.labels.slice(shown)
    return rest.length ? PART.gap + textRoom(`+${rest.length}`) + statesIn(rest).length * PART.labelState : 0
  }, PART.title - TITLE_LEAST)
}

function toggle(row: GraphRow): void {
  const next = new Set(opened.value)
  if (!next.delete(row.commit.sha)) {
    next.add(row.commit.sha)
    if (row.unread) emit('need', row.unread)
  }
  opened.value = next
}
function pickRow(row: GraphRow): void {
  const { sha } = row.commit
  emit('pick', row.flow ? { kind: 'flow', groupId: row.flow.groupId, sha } : { kind: 'commit', sha })
}
/** A label's state: the Flow's, or an ordinary branch in an open merge. */
function statesOf({ name, kind, state }: GraphLabel): StationFlowState[] {
  if (state) return [state]
  return (kind === 'base' || kind === 'local') && isMerging(props.merges, name) ? ['merging'] : []
}
/** The states of several labels, each once, the most urgent first. */
function statesIn(labels: readonly GraphLabel[]): StationFlowState[] {
  const found = new Set(labels.flatMap(statesOf))
  return FLOW_STATES.filter((state) => found.has(state))
}
const withStates = (label: GraphLabel): string => [label.name, ...statesOf(label).map((state) => word(`state.${state}`))].join(' · ')
function pickLabel(label: GraphLabel, element: HTMLElement): void {
  emit('pick', label.flow ? { kind: 'flow', groupId: label.flow.groupId } : { kind: 'branch', name: label.name, remote: label.kind === 'remote' })
  if (!label.flow) emit('menu', label.name, label.kind === 'remote', element)
}

/** Bring the row that shows a commit to the middle of the view. */
async function goTo(sha: string): Promise<void> {
  await nextTick()
  const at = graph.value.rowOf(sha)
  if (at < 0 || !scroller.value) return
  scroller.value.scrollTop = Math.max(0, at * ROW - (scroller.value.clientHeight - ROW) / 2)
  measure()
}
defineExpose({ goTo })
</script>

<style scoped>
.graph { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.graph-bar { display: flex; flex: none; align-items: center; gap: 8px; min-height: 45px; padding: 0 10px; border-bottom: 1px solid var(--fg2-line); }
.graph-sync { display: flex; align-items: center; gap: 8px; }
.graph-space { flex: 1; }
.graph-count { color: var(--fg2-text-2); font-weight: 600; white-space: nowrap; }
.graph button { font: inherit; color: inherit; cursor: pointer; }
.graph button:disabled { cursor: default; opacity: var(--fg2-control-disabled-opacity-strong); }
.graph button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -1px; }
.graph-modes { display: flex; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); overflow: hidden; }
.graph-modes button { height: 28px; padding: 0 10px; border: 0; background: none; color: var(--fg2-muted); white-space: nowrap; }
.graph-modes button[aria-pressed='true'] { background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.graph-icon { display: inline-grid; flex: none; place-items: center; width: 28px; height: 28px; padding: 0; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-control-surface-flat); }
.graph-note { margin: 0; padding: 10px 12px; color: var(--fg2-muted); }
.graph-note.is-error { color: var(--fg2-status-danger-fg); }
.graph-scroll { flex: 1; min-height: 0; overflow: auto; }
.graph-rows { position: relative; }
.graph-row { position: absolute; left: 0; right: 0; display: flex; align-items: center; gap: 6px; box-sizing: border-box; padding: 0 10px 0 4px; cursor: pointer; white-space: nowrap; }
.graph-row:hover { background: var(--fg2-splitter-hover-bg); }
.graph-row.is-picked { background: var(--fg2-splitter-active-bg); }
.graph-row.is-end { background: var(--fg2-status-info-bg); }
.graph-end { flex: none; height: 19px; padding: 0 6px; border: 1px solid var(--fg2-status-info-border); border-radius: 6px; color: var(--fg2-status-info-fg); font-size: var(--fg2-fs-xs); line-height: 19px; overflow: hidden; text-overflow: ellipsis; }
.graph-lines { flex: none; }
.graph-open { flex: none; width: 20px; height: 24px; padding: 0; border: 0; background: none; color: var(--fg2-muted); }
.graph-state { display: inline-flex; flex: none; }
/* Labels give way before the title. */
.graph-label { display: inline-flex; flex: 0 10000 auto; align-items: center; gap: 4px; min-width: 40px; max-width: 150px; height: 21px; padding: 0 6px; border: 1px solid var(--fg2-status-success-border); border-radius: 6px; background: var(--fg2-status-success-bg); }
.graph .graph-label { color: var(--fg2-status-success-fg); font-size: var(--fg2-fs-xs); }
.graph .graph-label.is-base { max-width: 200px; border-color: var(--fg2-status-info-border); background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.graph .graph-label.is-flow { flex-shrink: 0; border-color: var(--fg2-purple); background: color-mix(in srgb, var(--fg2-purple) 14%, transparent); color: var(--fg2-text-2); }
.graph .graph-label.is-remote { border-color: var(--fg2-muted-2); border-style: dashed; background: none; color: var(--fg2-muted); }
.graph-label-text { overflow: hidden; text-overflow: ellipsis; }
.graph-more { display: inline-flex; flex: none; align-items: center; gap: 4px; color: var(--fg2-muted); font-size: var(--fg2-fs-xs); }
.graph-more-states { display: inline-flex; gap: 4px; }
.graph-title { flex: 1 100 80px; min-width: 0; height: 100%; padding: 0; border: 0; background: none; overflow: hidden; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.graph .is-child .graph-title { color: var(--fg2-text-2); }
.graph-up { flex: none; color: var(--fg2-blue); font-weight: 700; }
.graph-author { flex: none; width: 84px; overflow: hidden; color: var(--fg2-muted); text-overflow: ellipsis; }
.graph-time { flex: none; width: 88px; color: var(--fg2-muted); text-align: right; font-variant-numeric: tabular-nums; }
.graph-row.is-tight { gap: 2px; padding: 0 4px; }
.is-tight .graph-more { gap: 1px; }
.is-tight .graph-more-states { display: inline-grid; gap: 1px; }
/* The title starts from nothing here, so the ends of a merge are cut only once it has no room left. */
.is-tight .graph-title { flex: 1 1 0; }
.is-tight .graph-end { flex: 0 1 auto; min-width: 0; padding: 0; border: 0; }
.is-tight .graph-time { width: min-content; line-height: 14px; white-space: normal; }
@container (max-width: 760px) {
  .graph-author { width: 56px; }
}
@container (max-width: 480px) {
  .graph-author { display: none; }
  .graph-label { max-width: 90px; }
}
/* The buttons of the base take a second line of their own; the side columns open below it. */
@container (max-width: 1040px) {
  .graph-bar.has-sync { flex-wrap: wrap; align-content: stretch; gap: 0 8px; height: 89px; }
  .graph-sync { order: 2; flex: 1 0 100%; }
}
/* A phone, or a middle column just wide enough to stand between the other two: the view switch takes a second line, so the
   buttons at both ends stay in view. Two 44px lines and the border; the window opens its side columns below this height. */
@container (max-width: 560px) or ((min-width: 761px) and (max-width: 900px)) {
  .graph-bar { flex-wrap: wrap; align-content: stretch; gap: 0 8px; height: 89px; }
  .graph-bar.has-sync { height: 133px; }
  .graph-modes { order: 1; flex: 1 0 100%; }
  .graph-modes button { flex: 1 1 auto; }
}
/* 32px buttons with a 44px high area, like the other Git buttons. */
html[data-device]:not([data-device='desktop']) .graph-icon { position: relative; width: 32px; height: 32px; }
html[data-device]:not([data-device='desktop']) .graph-icon::after { content: ''; position: absolute; inset: -6px; }
html[data-device]:not([data-device='desktop']) .graph-modes { overflow: visible; }
html[data-device]:not([data-device='desktop']) .graph-modes button { position: relative; height: 32px; }
html[data-device]:not([data-device='desktop']) .graph-modes button::after { content: ''; position: absolute; inset: -6px 0; }
html[data-device]:not([data-device='desktop']) .graph-open { width: 32px; height: 34px; }
</style>
