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
      <div class="graph-rows" :class="{ 'is-dim': ownLine }" role="list" :style="{ height: `${graph.rows.length * ROW}px` }">
        <div
          v-for="{ row, index, pick: own, end, ops, fit, rest, restStates } in visible"
          :key="row.key"
          class="graph-row"
          :class="{ 'is-picked': index === pickedRow, 'is-child': row.child, 'is-plain': mode === 'all', 'is-inner': mode === 'all' && row.commit.kind === 'internal_merge', [`is-${end}`]: !!end, 'is-tight': fit.tight, 'is-fresh': index === freshRow }"
          role="listitem"
          :data-sha="row.commit.sha"
          :style="{ top: `${index * ROW}px`, height: `${ROW}px` }"
          @click="emit('pick', own)"
          @contextmenu.prevent="openMenu(own, $event)"
          @animationend.self="flashed = fresh"
        >
          <svg class="graph-lines" :width="laneSpace" :height="ROW" fill="none" stroke-width="2" aria-hidden="true">
            <path v-for="(line, at) in row.lines" :key="at" :class="{ 'is-own': ownLine && line.owner === ownLine }" :d="pathOf(line)" :stroke="colorOf(line.color)" />
            <circle :class="{ 'is-own': ownLine && row.owner === ownLine }" :cx="laneX(row.lane)" :cy="ROW / 2" :r="dotOf(row)" :fill="row.open ? 'var(--fg2-panel)' : colorOf(row.lane)" :stroke="colorOf(row.lane)" />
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
          <button type="button" class="graph-title" :aria-current="index === pickedRow || undefined" :title="titleOf(row)">{{ titleOf(row) }}</button>
          <span v-if="end" class="graph-end" :data-end="end">{{ word(end) }}</span>
          <button v-for="label in row.labels.slice(0, fit.labels)" :key="`${label.kind}:${label.name}`" type="button" class="graph-label" :class="`is-${label.kind}`" :title="hintOf(label)" @click.stop="emit('pick', labelPick(label))" @contextmenu.prevent.stop="openMenu(labelPick(label), $event)">
            <GitIcon :name="KIND_ICONS[label.kind]" :size="13" />
            <span class="graph-label-text"><span class="graph-label-head">{{ headOf(label.text) }}</span><span class="graph-label-tail">{{ tailOf(label.text) }}</span></span>
            <span v-for="state in statesOf(label)" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="14" /></span>
          </button>
          <span v-if="row.state" class="graph-state" role="img" :style="{ color: STATE_COLORS[row.state] }" :title="word(`state.${row.state}`)" :aria-label="word(`state.${row.state}`)"><GitIcon :name="row.state" :size="16" /></span>
          <span v-if="rest.length" class="graph-more" :title="rest.map(nameOf).join('\n')">
            <span>{{ moreText(rest.length, fit.labels) }}</span>
            <span v-for="state in restStates" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="13" /></span>
          </span>
          <span class="graph-gap" />
          <span v-if="row.unpushed" class="graph-up" role="img" :title="word('unpushed')" :aria-label="word('unpushed')">↑</span>
          <span v-else-if="row.unfetched" class="graph-up is-down" role="img" :title="word('not_fetched')" :aria-label="word('not_fetched')">↓</span>
          <span class="graph-side">
            <span class="graph-facts">
              <span v-if="row.count && !end" class="graph-commits">{{ countText(row.count) }}</span>
              <time class="graph-time" :datetime="row.commit.committedAt ?? undefined">{{ shortTime(row.commit.committedAt) }}</time>
            </span>
            <span v-if="ops.length" class="graph-acts">
              <template v-for="op in ops" :key="op">
                <CopyButton v-if="op === 'copy'" v-slot="{ state }" class="graph-act" :text="row.commit.sha" :label="word('copy')" :done-label="word('copied')" :failed-label="word('copy_failed')" :name="word('copy')" :title="word('copy')" data-op="copy" @click.stop="emit('pick', own)"><GitIcon :name="state === 'done' ? 'ok' : state === 'failed' ? 'x' : OP_ICONS.copy" /></CopyButton>
                <button v-else type="button" class="graph-act" :title="word(op)" :aria-label="word(op)" :data-op="op" @click.stop="act(op, own, $event)"><GitIcon :name="OP_ICONS[op]" /></button>
              </template>
            </span>
          </span>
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
import CopyButton from '../../components/ui/CopyButton.vue'
import { buildGraph, commitTitle, fitRow, flowTitle, pickedSha, rowPick, shortTime, STATE_COLORS, type GraphLabel, type GraphLine, type GraphMode, type GraphRow, type RowFit, type StationGraph, type StationPick } from './stationGraph'
import { isMerging, OP_ICONS, type MenuPlace, type MergeEnds, type PickAction, type StationOp } from './stationBranches'
import { FLOW_STATES, type StationFlowState, type StationHistory, type StationMerge } from './stationWire'

const props = withDefaults(defineProps<{
  history: StationHistory | null
  pick: StationPick | null
  merges: readonly StationMerge[]
  /** The branches of the merge being set up; null while none is. */
  ends: MergeEnds | null
  /** The first page is being read. */
  refreshing: boolean
  loadingMore: boolean
  error: string
  /** What can be done with a pick. */
  actionsOf?: (pick: StationPick) => PickAction[]
  /** The commit that was just made. */
  fresh?: string | null
}>(), { actionsOf: () => [], fresh: null })
const emit = defineEmits<{
  refresh: []
  more: []
  /** Read again what failed. */
  retry: []
  /** An opened merge holds a commit that has not been read yet. */
  need: [sha: string]
  pick: [pick: StationPick]
  /** An icon of a row was pressed. */
  pickAct: [op: StationOp, pick: StationPick, button: HTMLElement]
  /** A row or a label was right-clicked. */
  pickMenu: [pick: StationPick, at: MenuPlace]
}>()

const MODES: readonly GraphMode[] = ['flow', 'all']
const ROW = 34
const LANE = 15
/** Rows drawn beyond the visible ones, on each side. */
const AROUND = 12
/** The next page is asked for this many rows before the end. */
const AHEAD = 20
const MAX_LABELS = 3
/** The most each part of a row takes, by the styles below; `open` is the touch size. */
const PART = { gap: 8, sides: 22, open: 32, state: 16, moreState: 17, labelState: 18, labelSides: 31, label: 156, labelLeast: 46, endSides: 16, up: 12, time: 82, act: 28, actGap: 3 }
/** The least a title keeps while labels can still give way, and the same beside the mark of a merge being set up. */
const TITLE_LEAST = 104
const TITLE_LEAST_MARKED = 60
/** What a row offers only in its menu. */
const MENU_ONLY: readonly StationOp[] = ['delete', 'fetch', 'push']
const KIND_ICONS = { base: 'star', local: 'git', remote: 'cloud', flow: 'flow' } as const
const COLORS = ['blue', 'cyan', 'orange', 'purple', 'yellow', 'violet', 'status-danger-fg']

const { t } = useI18n({ useScope: 'global' })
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
/** The commit whose line is picked; '' for none, and for the base's, which dims nothing. */
const ownLine = computed(() => graph.value.rows[pickedRow.value]?.owner ?? '')
/** The new commit that has already flashed: its row may be drawn again. */
const flashed = ref<string | null>(null)
const freshRow = computed(() => (props.fresh && props.fresh !== flashed.value ? graph.value.rowOf(props.fresh) : -1))
type End = 'merge_from' | 'merge_into'
/** The rows of the merge being set up. */
const endsAt = computed(() => {
  const { history, ends } = props
  const rows = new Map<number, End>()
  if (!history || !ends) return rows
  for (const [side, name] of [['merge_into', ends.target], ['merge_from', ends.source]] as const) {
    const sha = pickedSha(history, { kind: 'branch', name, remote: false })
    if (sha) rows.set(graph.value.rowOf(sha), side)
  }
  return rows
})
const range = computed(() => {
  const first = Math.min(Math.floor(top.value / ROW), Math.max(0, graph.value.rows.length - 1))
  return { from: Math.max(0, first - AROUND), to: first + Math.ceil(height.value / ROW) + AROUND }
})
const visible = computed(() => graph.value.rows.slice(range.value.from, range.value.to).map((row, at) => {
  const index = range.value.from + at
  const pick = rowPick(row)
  const end = endsAt.value.get(index)
  const ops = props.actionsOf(pick).filter(({ op, blocked }) => blocked === null && !MENU_ONLY.includes(op)).map(({ op }) => op)
  const fit = fitOf(row, end, ops.length)
  const rest = row.labels.slice(fit.labels)
  return { row, index, pick, end, ops, fit, rest, restStates: statesIn(rest) }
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
/** An opened row still lacks commits. */
const lacking = computed(() => graph.value.rows.some((row) => row.expanded && row.unread !== null))
watch(() => (nearEnd.value || lacking.value) && !!props.history?.nextCursor && !props.loadingMore && !props.refreshing && !props.error, (wanted) => {
  if (wanted) emit('more')
}, { immediate: true, flush: 'post' })

const laneX = (lane: number): number => 9 + lane * LANE
/** The same in every row, so that all titles begin at one place. */
const laneSpace = computed(() => graph.value.lanes * LANE + 6)
const dotOf = (row: GraphRow): number => (row.commit.kind === 'internal_merge' && !row.open ? 3 : row.child || mode.value === 'all' ? 4 : 5)
const colorOf = (lane: number): string => `var(--fg2-${lane === 0 ? COLORS[0] : COLORS[1 + ((lane - 1) % (COLORS.length - 1))]})`
function pathOf({ part, from, to }: GraphLine): string {
  const [start, end] = part === 'in' ? [0, ROW / 2] : part === 'out' ? [ROW / 2, ROW] : [0, ROW]
  const middle = (start + end) / 2
  return from === to
    ? `M${laneX(from)} ${start}V${end}`
    : `M${laneX(from)} ${start}C${laneX(from)} ${middle} ${laneX(to)} ${middle} ${laneX(to)} ${end}`
}

const merged = (name: string): string => t('gui.git.station.merged_branch', { name })
function titleOf(row: GraphRow): string {
  if (row.flow) return flowTitle(row.flow)
  return props.history && mode.value === 'flow' && !row.open && !row.child ? commitTitle(props.history, row.commit, merged) : row.commit.subject
}
const countText = (n: number): string => t('gui.git.station.row_commits', { n })
const moreText = (n: number, drawn: number): string => t(`gui.git.station.${drawn ? 'more_labels' : 'only_labels'}`, { n })

// A long name loses its folder first.
const headOf = (text: string): string => text.slice(0, text.lastIndexOf('/') + 1)
const tailOf = (text: string): string => text.slice(text.lastIndexOf('/') + 1)
const nameOf = (label: GraphLabel): string => (label.origin ? `origin/${label.name}` : label.name)
const hintOf = (label: GraphLabel): string => `${word(`group.${label.origin ? 'base' : label.kind === 'flow' ? 'managed' : label.kind}`)} · ${nameOf(label)}`

/** The room a small text takes at most. */
const textRoom = (text: string): number => [...text].reduce((sum, letter) => sum + (letter < '\u1100' ? 7.5 : 11), 0)
/** The room a label needs to show the last part of its name. */
const labelRoom = (label: GraphLabel): number =>
  PART.gap + Math.max(PART.labelLeast, Math.min(PART.label, PART.labelSides + statesOf(label).length * PART.labelState + textRoom(tailOf(label.text))))
function fitOf(row: GraphRow, end: End | undefined, acts: number): RowFit {
  const drawn = row.labels.slice(0, MAX_LABELS)
  if (!width.value) return { labels: drawn.length, tight: false }
  const facts = PART.time + (row.count && !end ? PART.gap + textRoom(countText(row.count)) : 0)
  const parts = [
    end ? TITLE_LEAST_MARKED : TITLE_LEAST,
    // The empty part between the two sides has a gap of its own.
    0,
    Math.max(facts, acts * (PART.act + PART.actGap) - PART.actGap),
    ...(mode.value === 'flow' ? [PART.open] : []),
    ...(row.state ? [PART.state] : []),
    ...(row.unpushed || row.unfetched ? [PART.up] : []),
    ...(end ? [PART.endSides + textRoom(word(end))] : []),
  ]
  const used = parts.reduce((sum, part) => sum + PART.gap + part, PART.sides + laneSpace.value)
  return fitRow(width.value - used, drawn.map(labelRoom), (shown) => {
    const rest = row.labels.slice(shown)
    return rest.length ? PART.gap + textRoom(moreText(rest.length, shown)) + statesIn(rest).length * PART.moreState : 0
  }, end ? Infinity : PART.gap + PART.labelLeast)
}

function toggle(row: GraphRow): void {
  const next = new Set(opened.value)
  if (!next.delete(row.commit.sha)) {
    next.add(row.commit.sha)
    if (row.unread) emit('need', row.unread)
  }
  opened.value = next
}
/** What a label marks: its Flow's state, or an ordinary branch in an open merge. */
function statesOf({ name, kind, state }: GraphLabel): StationFlowState[] {
  if (state) return [state]
  return (kind === 'base' || kind === 'local') && isMerging(props.merges, name) ? ['merging'] : []
}
/** The states of several labels, each once, the most urgent first. */
function statesIn(labels: readonly GraphLabel[]): StationFlowState[] {
  const found = new Set(labels.flatMap(statesOf))
  return FLOW_STATES.filter((state) => found.has(state))
}
/** Origin's base stands for the base itself. */
const labelPick = (label: GraphLabel): StationPick =>
  label.flow ? { kind: 'flow', groupId: label.flow.groupId } : { kind: 'branch', name: label.name, remote: label.kind === 'remote' && !label.origin }
function openMenu(pick: StationPick, event: MouseEvent): void {
  emit('pick', pick)
  emit('pickMenu', pick, { x: event.clientX, y: event.clientY })
}
function act(op: StationOp, pick: StationPick, event: MouseEvent): void {
  emit('pick', pick)
  emit('pickAct', op, pick, event.currentTarget as HTMLElement)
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
.graph-scroll { flex: 1; min-height: 0; padding: 6px 0 20px; overflow: auto; }
.graph-rows { position: relative; }
.graph-row { position: absolute; left: 0; right: 0; display: flex; align-items: center; gap: 8px; box-sizing: border-box; padding: 0 10px 0 12px; cursor: pointer; white-space: nowrap; }
.graph-row:hover { background: var(--fg2-splitter-hover-bg); }
.graph-row.is-picked { background: var(--fg2-splitter-active-bg); }
.graph-row.is-merge_from { background: var(--fg2-status-success-bg); box-shadow: inset 3px 0 var(--fg2-status-success-fg); }
.graph-row.is-merge_into { background: var(--fg2-status-info-bg); box-shadow: inset 3px 0 var(--fg2-status-info-fg); }
.graph-row:has(.graph-title:focus-visible) { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
.graph-row.is-fresh { animation: graph-fresh 1.6s; }
@keyframes graph-fresh { 0%, 60% { background: var(--fg2-splitter-active-bg); } }
.graph-end { flex: none; padding: 1px 8px; border-radius: 6px; background: var(--fg2-status-success-fg); color: var(--fg2-bg); font-size: var(--fg2-fs-xs); font-weight: 750; }
.is-merge_into .graph-end { background: var(--fg2-status-info-fg); }
.graph-lines { flex: none; }
.is-dim .graph-lines > * { opacity: .38; }
.is-dim .graph-lines > .is-own { opacity: 1; stroke-width: 3.2; }
.is-dim .is-picked .graph-lines circle { opacity: 1; }
.graph-open { flex: none; width: 20px; height: 24px; padding: 0; border: 0; border-radius: 5px; background: none; }
.graph .graph-open { color: var(--fg2-muted); }
.graph button.graph-open:hover { background: var(--fg2-splitter-hover-bg); color: var(--fg2-text); }
.graph-state { display: inline-flex; flex: none; }
.graph-title { flex: 0 30 auto; min-width: 104px; height: 100%; padding: 0; border: 0; background: none; overflow: hidden; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.graph .graph-title { font-size: var(--fg2-fs-body); font-weight: 600; }
.graph .graph-title:focus-visible { outline: none; }
.graph .is-child .graph-title, .graph .is-plain .graph-title { color: var(--fg2-text-2); font-weight: 400; }
.graph .is-inner .graph-title { color: var(--fg2-muted-2); }
.is-merge_from .graph-title, .is-merge_into .graph-title { min-width: 60px; }
.graph-label { display: inline-flex; flex: 0 1 auto; align-items: center; gap: 4px; min-width: 46px; max-width: 156px; height: 22px; padding: 0 7px 0 5px; border: 1px solid; border-radius: 6px; }
.graph .graph-label { background: var(--fg2-status-success-bg); color: var(--fg2-status-success-fg); font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; font-size: var(--fg2-fs-xs); }
.graph .graph-label.is-base { background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.graph .graph-label.is-flow { flex-shrink: 0; background: color-mix(in srgb, var(--fg2-purple) 14%, transparent); color: color-mix(in srgb, var(--fg2-purple) 55%, var(--fg2-text)); font-weight: 600; }
.graph .graph-label.is-remote { border-style: dashed; background: color-mix(in srgb, var(--fg2-muted) 14%, transparent); color: var(--fg2-text-2); }
.graph-label:hover { filter: brightness(1.25); }
.graph-label-text { display: flex; min-width: 0; overflow: hidden; }
.graph-label-head, .graph-label-tail { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.graph-label-head { flex-shrink: 10000; }
.graph-more { display: inline-flex; flex: none; align-items: center; gap: 4px; color: var(--fg2-text-2); }
.graph-gap { flex: 1; }
.graph-up { flex: none; color: var(--fg2-blue); font-size: var(--fg2-fs-body); font-weight: 800; }
.graph-up.is-down { color: var(--fg2-text-2); }
/* The icons take the place of the count and the time, and the wider of the two keeps it. */
.graph-side { display: inline-grid; flex: none; align-items: center; justify-items: end; color: var(--fg2-muted); }
.graph-facts, .graph-acts { display: flex; grid-area: 1 / 1; align-items: center; }
.graph-facts { gap: 8px; }
.graph-time { width: 82px; text-align: right; font-variant-numeric: tabular-nums; }
.graph-acts { gap: 3px; visibility: hidden; }
.graph-row:is(:hover, .is-picked, :focus-within) .graph-acts { visibility: visible; }
.graph-row:is(:hover, .is-picked, :focus-within) .graph-facts:not(:only-child) { visibility: hidden; }
.graph .graph-act { display: inline-grid; place-items: center; width: 28px; height: 26px; padding: 0; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-control-surface-flat); color: var(--fg2-control-fg); }
.graph .graph-act:hover { border-color: var(--fg2-control-hover-border); background: var(--fg2-splitter-hover-bg); }
/* No room even without labels: the title gives way, and the time stays in view over the lines. */
.is-tight .graph-title { min-width: 0; }
.is-tight .graph-side { position: sticky; right: 0; background: var(--fg2-panel); }
@media (prefers-reduced-motion: reduce) {
  .graph-row.is-fresh { animation: none; }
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
html[data-device]:not([data-device='desktop']) .graph-act { height: 32px; }
</style>
