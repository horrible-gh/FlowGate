<template>
  <section class="graph" :aria-label="word('graph')" data-test="station-graph">
    <div class="graph-bar">
      <slot name="start" />
      <div class="graph-modes" role="group" :aria-label="word('graph')">
        <button v-for="item in MODES" :key="item" type="button" :aria-pressed="mode === item" :data-mode="item" :title="word(`mode_${item}`)" @click="mode = item"><span>{{ word(`mode_${item}`) }}</span></button>
      </div>
      <button type="button" class="graph-icon" :disabled="refreshing" :title="word('refresh')" :aria-label="word('refresh')" data-test="graph-refresh" @click="emit('refresh')"><GitIcon name="refresh" /></button>
      <div class="graph-sync"><slot name="sync" /></div>
      <slot name="end" />
    </div>
    <slot name="band" />
    <p v-if="error" class="graph-note is-error" role="alert">{{ error }} <button type="button" class="graph-icon" :title="word('refresh')" :aria-label="word('refresh')" data-test="graph-retry" @click="emit('retry')"><GitIcon name="refresh" /></button></p>
    <p v-if="!history && !error" class="graph-note" role="status">{{ word('loading') }}</p>
    <div v-if="history" ref="scroller" class="graph-scroll" data-test="graph-scroll" @scroll="measure">
      <div class="graph-rows" :class="{ 'is-dim': ownLine }" role="list" :style="{ height: `${graph.rows.length * ROW}px` }">
        <div
          v-for="{ row, index, pick: own, marks, lead, ops, fit, rest, restStates } in visible"
          :key="row.key"
          class="graph-row"
          :class="{ 'is-picked': index === pickedRow, 'is-child': row.child, 'is-plain': mode === 'all', 'is-inner': mode === 'all' && row.commit.kind === 'internal_merge', 'is-merge_from': marks.some(({ end }) => end === 'merge_from'), 'is-merge_into': marks.some(({ end }) => end === 'merge_into'), 'is-squeezed': fit.squeezed, 'is-over': fit.acts !== null, 'is-tight': fit.tight, 'is-fresh': index === freshRow }"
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
          <button type="button" class="graph-title" :aria-current="index === pickedRow || undefined" :title="titleOf(row)" :style="[{ minWidth: `${fit.title}px` }, atMost(fit.acts === null ? null : fit.title)]">{{ titleOf(row) }}</button>
          <span v-for="mark in lead" :key="mark.end" class="graph-end" :data-end="mark.end" :title="markHint(mark, marks)" :style="atMost(markMost(fit, marks))">{{ word(mark.end) }}</span>
          <template v-for="label in row.labels.slice(0, fit.labels)" :key="`${label.kind}:${label.name}`">
            <span v-for="mark in marks.filter((item) => !lead.includes(item) && isMarked(label, item))" :key="mark.end" class="graph-end" :data-end="mark.end" :title="markHint(mark, marks)" :style="atMost(markMost(fit, marks))">{{ word(mark.end) }}</span>
            <button type="button" class="graph-label" :class="`is-${label.kind}`" :title="hintOf(label)" :style="atMost(fit.label)" @click.stop="emit('pick', labelPick(label))" @contextmenu.prevent.stop="openMenu(labelPick(label), $event)">
              <GitIcon :name="KIND_ICONS[label.kind]" :size="13" />
              <span class="graph-label-text">{{ fit.whole ? label.text : tailOf(label.text) }}</span>
              <span v-for="state in statesOf(label)" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="14" /></span>
            </button>
          </template>
          <span v-if="row.state" class="graph-state" role="img" :style="{ color: STATE_COLORS[row.state] }" :title="word(`state.${row.state}`)" :aria-label="word(`state.${row.state}`)"><GitIcon :name="row.state" :size="16" /></span>
          <span v-if="rest.length" class="graph-more" :title="rest.map(nameOf).join('\n')" :style="atMost(fit.more)">
            <span class="graph-more-text">{{ moreText(rest.length) }}</span>
            <span v-for="state in restStates" :key="state" class="graph-state" role="img" :style="{ color: STATE_COLORS[state] }" :title="word(`state.${state}`)" :aria-label="word(`state.${state}`)"><GitIcon :name="state" :size="13" /></span>
          </span>
          <span class="graph-gap" />
          <span v-if="row.unpushed" class="graph-up" role="img" :title="word('unpushed')" :aria-label="word('unpushed')">↑</span>
          <span v-else-if="row.unfetched" class="graph-up is-down" role="img" :title="word('not_fetched')" :aria-label="word('not_fetched')">↓</span>
          <span v-if="fit.time || ops.length" class="graph-side">
            <span v-if="fit.time" class="graph-facts">
              <span v-if="row.count && fit.count" class="graph-commits">{{ countText(row.count) }}</span>
              <time class="graph-time" :datetime="row.commit.committedAt ?? undefined">{{ shortTime(row.commit.committedAt) }}</time>
            </span>
            <span v-if="ops.length" class="graph-acts" :style="atMost(fit.acts, PART.actSides)">
              <template v-for="op in ops" :key="op">
                <CopyButton v-if="op === 'copy'" v-slot="{ state }" class="graph-act" :text="row.commit.sha" :label="opText(op, own)" :done-label="opText(op, own)" :failed-label="word('copy_failed')" :name="opText(op, own)" :title="opText(op, own)" data-op="copy" @click.stop="emit('pick', own)" @copied="(done) => done && emit('copied', row.commit.sha.slice(0, 7))"><GitIcon :name="state === 'failed' ? 'x' : OP_ICONS.copy" /></CopyButton>
                <button v-else type="button" class="graph-act" :title="opText(op, own)" :aria-label="opText(op, own)" :data-op="op" @click.stop="act(op, own, $event)"><GitIcon :name="OP_ICONS[op]" /></button>
              </template>
            </span>
          </span>
        </div>
      </div>
      <p v-if="loadingMore" class="graph-note" role="status">{{ word('loading') }}</p>
    </div>
    <button v-if="graph.old" type="button" class="graph-old" :aria-expanded="withOld" data-test="graph-old" @click="toggleOld"><span aria-hidden="true">{{ withOld ? '▾' : '▸' }}</span>{{ word('old_branches') }} <b>{{ graph.old }}</b></button>
  </section>
</template>

<script setup lang="ts">
// The Git station's middle column: the project's commit history as a graph. The window reads the history and hands it
// in; this part folds it, draws the rows near the visible ones and asks for the next page near the end.
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon from './GitIcon.vue'
import CopyButton from '../../components/ui/CopyButton.vue'
import { buildGraph, commitTitle, fitRow, flowTitle, LABEL_LEAST, LABEL_MOST, laneGap, leastRow, PART_GAP, pickedSha, rowFit, rowPick, shortTime, STATE_COLORS, type GraphLabel, type GraphLine, type GraphMode, type GraphRow, type RowFit, type StationGraph, type StationPick } from './stationGraph'
import { isMerging, OP_ICONS, opLabel, type MenuPlace, type MergeEnds, type PickAction, type StationOp } from './stationBranches'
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
  /** The older branches were unfolded; these are their ends. */
  old: [tips: string[]]
  pick: [pick: StationPick]
  /** An icon of a row was pressed. */
  pickAct: [op: StationOp, pick: StationPick, button: HTMLElement]
  /** A row or a label was right-clicked. */
  pickMenu: [pick: StationPick, at: MenuPlace]
  /** A commit's number was put on the clipboard; this is the number as it is shown. */
  copied: [sha: string]
}>()

const MODES: readonly GraphMode[] = ['flow', 'all']
const ROW = 34
/** Rows drawn beyond the visible ones, on each side. */
const AROUND = 12
/** The next page is asked for this many rows before the end. */
const AHEAD = 20
const MAX_LABELS = 3
/** What each part of a row takes, by the styles below. */
const PART = { gap: PART_GAP.full, sides: 22, closeSides: 16, open: 20, openTouch: 32, state: 16, moreState: 17, labelState: 18, labelSides: 31, endSides: 16, up: 12, time: 82, act: 28, actGap: 3, actSides: 9 }
/** What a row offers only in its menu. */
const MENU_ONLY: readonly StationOp[] = ['delete', 'fetch', 'push']
const KIND_ICONS = { base: 'star', local: 'git', remote: 'cloud', flow: 'flow' } as const
const COLORS = ['blue', 'cyan', 'orange', 'purple', 'yellow', 'violet', 'status-danger-fg']

const { t } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const mode = ref<GraphMode>('flow')
const opened = ref<ReadonlySet<string>>(new Set())
/** The older branches are drawn. */
const withOld = ref(false)
const scroller = ref<HTMLElement | null>(null)
const top = ref(0)
const height = ref(0)
/** 0 until it is measured. */
const width = ref(0)

const graph = computed((): StationGraph => (props.history ? buildGraph(props.history, mode.value, opened.value, withOld.value) : { rows: [], lanes: 1, rowOf: () => -1, old: 0, oldTips: [], oldRow: -1, inOld: () => false }))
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
interface Mark {
  end: End
  /** The branch it is about. */
  name: string
}
/** The rows of the merge being set up; both of its branches may be in one. */
const endsAt = computed(() => {
  const { history, ends } = props
  const rows = new Map<number, Mark[]>()
  if (!history || !ends) return rows
  for (const [end, name] of [['merge_from', ends.source], ['merge_into', ends.target]] as const) {
    const sha = pickedSha(history, { kind: 'branch', name, remote: false })
    if (!sha) continue
    const index = graph.value.rowOf(sha)
    rows.set(index, [...(rows.get(index) ?? []), { end, name }])
  }
  return rows
})
const isMarked = (label: GraphLabel, mark: Mark): boolean => (label.kind === 'base' || label.kind === 'local') && label.name === mark.name
/** Two marks in one row tell their branches apart, also where a label is left out. */
const markHint = (mark: Mark, marks: readonly Mark[]): string => (marks.length > 1 ? `${word(mark.end)} · ${mark.name}` : word(mark.end))
/** The most that each mark of a row gets. */
const markMost = (fit: RowFit, marks: readonly Mark[]): number | null => (fit.mark === null ? null : (fit.mark - PART.gap * (marks.length - 1)) / marks.length)
const range = computed(() => {
  const first = Math.min(Math.floor(top.value / ROW), Math.max(0, graph.value.rows.length - 1))
  return { from: Math.max(0, first - AROUND), to: first + Math.ceil(height.value / ROW) + AROUND }
})
const visible = computed(() => graph.value.rows.slice(range.value.from, range.value.to).map((row, at) => {
  const index = range.value.from + at
  const pick = rowPick(row)
  const marks = endsAt.value.get(index) ?? []
  const ops = props.actionsOf(pick).filter(({ op, blocked }) => blocked === null && !MENU_ONLY.includes(op)).map(({ op }) => op)
  const fit = fitOf(row, marks, ops.length)
  const rest = row.labels.slice(fit.labels)
  // One mark stands before all labels; of two, each stands before the label of its branch.
  const lead = marks.length > 1 ? marks.filter((mark) => !row.labels.slice(0, fit.labels).some((label) => isMarked(label, mark))) : marks
  return { row, index, pick, marks, lead, ops, fit, rest, restStates: statesIn(rest) }
}))

function measure(): void {
  top.value = scroller.value?.scrollTop ?? 0
  height.value = scroller.value?.clientHeight ?? 0
  width.value = scroller.value?.clientWidth ?? 0
}
const resized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
watch(scroller, (element) => {
  resized?.disconnect()
  if (element) {
    resized?.observe(element)
    readFonts(element)
  }
  measure()
}, { flush: 'post' })
onBeforeUnmount(() => resized?.disconnect())

const nearEnd = computed(() => (top.value + height.value) / ROW + AHEAD >= graph.value.rows.length)
/** An opened row still lacks commits. */
const lacking = computed(() => graph.value.rows.some((row) => row.expanded && row.unread !== null))
watch(() => (nearEnd.value || lacking.value) && !!props.history?.nextCursor && !props.loadingMore && !props.refreshing && !props.error, (wanted) => {
  if (wanted) emit('more')
}, { immediate: true, flush: 'post' })

const gap = computed(() => laneGap(width.value, graph.value.lanes))
const laneX = (lane: number): number => 9 + lane * gap.value
/** The same in every row, so that all titles begin at one place. Lanes that go past a fifth of the graph, or would push a row out of it, are cut off. */
const laneSpace = computed(() => {
  const all = Math.ceil(Math.max(graph.value.lanes * gap.value + 6, laneX(graph.value.lanes - 1) + 8))
  if (!width.value) return all
  const others = graph.value.rows.reduce((most, row, index) => {
    const { full, closer } = fixedOf(row)
    return Math.max(most, full - closer + leastRow(row.labels.length, endsAt.value.get(index)?.length ?? 0))
  }, 0)
  return Math.min(all, Math.max(laneX(0) + 8, Math.floor(Math.min(width.value / 5, width.value - others))))
})
const dotOf = (row: GraphRow): number => Math.min(gap.value / 2, row.commit.kind === 'internal_merge' && !row.open ? 3 : row.child || mode.value === 'all' ? 4 : 5)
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
const moreText = (n: number): string => t('gui.git.station.more_labels', { n })
const opText = (op: StationOp, pick: StationPick): string => opLabel(op, pick, props.history, word)

/** A name without its folder. */
const tailOf = (text: string): string => text.slice(text.lastIndexOf('/') + 1)
const nameOf = (label: GraphLabel): string => (label.origin ? `origin/${label.name}` : label.name)
const hintOf = (label: GraphLabel): string => `${word(`group.${label.kind === 'flow' ? 'managed' : label.kind}`)} · ${nameOf(label)}`

// ── The widths of the texts in a row ──
const LABEL_FONT = "ui-monospace, Consolas, 'Liberation Mono', monospace"
const pen = typeof CanvasRenderingContext2D === 'undefined' ? null : document.createElement('canvas').getContext('2d')
type RowText = 'title' | 'label' | 'end' | 'plain'
const fonts = shallowRef<Record<RowText, string> | null>(null)
function readFonts(element: HTMLElement): void {
  const style = getComputedStyle(element)
  const font = (weight: number, size: string, family = style.fontFamily): string => `${weight} ${style.getPropertyValue(`--fg2-fs-${size}`).trim()} ${family}`
  fonts.value = { title: font(600, 'body'), label: font(600, 'xs', LABEL_FONT), end: font(750, 'xs'), plain: font(400, 'sub') }
}
/** The width of a text, rounded up; a generous guess where it cannot be measured. */
function textWidth(text: string, as: RowText): number {
  if (!pen || !fonts.value) return [...text].reduce((sum, letter) => sum + (letter < '\u1100' ? 7.5 : 11), 0)
  pen.font = fonts.value[as]
  return Math.ceil(pen.measureText(text).width) + 1
}

function labelRoom(label: GraphLabel): { whole: number; tail: number } {
  const wide = (text: string): number => Math.max(LABEL_LEAST, PART.labelSides + statesOf(label).length * PART.labelState + textWidth(text, 'label'))
  return { whole: wide(label.text), tail: Math.min(LABEL_MOST, wide(tailOf(label.text))) }
}
const touch = (): boolean => (document.documentElement.dataset.device ?? 'desktop') !== 'desktop'
/**
 * The parts of a row that never give way, besides the lanes: what they take with their gaps, how much less with closer
 * ones, and what of that the icons may lie over.
 */
function fixedOf(row: GraphRow): { full: number; closer: number; under: number } {
  const before = mode.value === 'flow' ? [touch() ? PART.openTouch : PART.open] : []
  // The empty part between the two sides has a gap of its own.
  const end = [0, ...(row.unpushed || row.unfetched ? [PART.up] : [])]
  const after = [...(row.state ? [PART.state] : []), ...end]
  return {
    under: end.reduce((sum, part) => sum + part + PART_GAP.close, 0),
    full: [...before, ...after].reduce((sum, part) => sum + part + PART.gap, PART.sides + PART.gap),
    closer: PART.sides - PART.closeSides + after.length * (PART_GAP.full - PART_GAP.close),
  }
}
function fitOf(row: GraphRow, marks: readonly Mark[], icons: number): RowFit {
  const drawn = row.labels.slice(0, MAX_LABELS)
  if (!width.value) return rowFit(drawn.length, marks.length > 0)
  const { full, closer, under } = fixedOf(row)
  const acts = icons && icons * (PART.act + PART.actGap) - PART.actGap
  return fitRow({
    room: width.value - laneSpace.value - full,
    closer,
    title: textWidth(titleOf(row), 'title'),
    labels: drawn.map(labelRoom),
    more: (shown) => {
      const rest = row.labels.slice(shown)
      return rest.length ? textWidth(moreText(rest.length), 'plain') + statesIn(rest).length * PART.moreState : 0
    },
    side: (count) => PART.gap + Math.max(PART.time + (row.count && count ? PART.gap + textWidth(countText(row.count), 'plain') : 0), acts),
    acts,
    under,
    mark: marks.reduce((sum, { end }, at) => sum + (at ? PART.gap : 0) + PART.endSides + textWidth(word(end), 'end'), 0),
    marks: marks.length,
  })
}
/** `sides` is the padding that `px` leaves out: a width holds the padding too. */
const atMost = (px: number | null, sides = 0): { maxWidth: string } | undefined => (px === null ? undefined : { maxWidth: `${px + sides}px` })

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

function scrollRows(px: number): void {
  if (!scroller.value) return
  scroller.value.scrollTop = Math.max(0, px)
  measure()
}
/** Bring the row that shows a commit to the middle of the view, with the older branches when only they have it. */
async function goTo(sha: string): Promise<void> {
  await nextTick()
  if (graph.value.inOld(sha)) {
    withOld.value = true
    await nextTick()
  }
  const at = graph.value.rowOf(sha)
  if (at >= 0 && scroller.value) scrollRows(at * ROW - (scroller.value.clientHeight - ROW) / 2)
}
function toggleOld(): void {
  withOld.value = !withOld.value
  if (withOld.value) emit('old', graph.value.oldTips)
}
/** Bring the first older branch to the top of the view. */
async function goToOld(): Promise<void> {
  await nextTick()
  if (graph.value.oldRow >= 0) scrollRows(graph.value.oldRow * ROW)
}
/** Close every row and go to the top. */
function startOver(): void {
  opened.value = new Set()
  scrollRows(0)
}
defineExpose({ goTo, goToOld, startOver })
</script>

<style scoped>
.graph { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
/* What does not fit goes on to the next line whole: no button ever leaves the window. */
.graph-bar { display: flex; flex: none; flex-wrap: wrap; align-items: center; align-content: center; gap: 7px; min-height: 50px; padding: 8px 10px; border-bottom: 1px solid var(--fg2-line); }
/* The base and its buttons, at the right end. */
.graph-sync { display: flex; flex: 1 0 auto; align-items: center; justify-content: flex-end; gap: 7px; }
.graph button { font: inherit; color: inherit; cursor: pointer; }
.graph button:disabled { cursor: default; opacity: var(--fg2-control-disabled-opacity-strong); }
.graph button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -1px; }
/* It gets a little narrower before a button goes on to the next line. */
.graph-modes { display: flex; flex: 1000 1 120px; max-width: max-content; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); overflow: hidden; }
.graph-modes button { min-width: 0; height: 30px; padding: 0 8px; border: 0; background: none; color: var(--fg2-muted); white-space: nowrap; }
.graph-modes span { display: block; overflow: hidden; text-overflow: ellipsis; }
.graph-modes button[aria-pressed='true'] { background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.graph-icon { display: inline-grid; flex: none; place-items: center; width: 28px; height: 30px; padding: 0; border: 1px solid transparent; border-radius: var(--fg2-control-radius); background: none; }
.graph-icon:hover:not(:disabled) { background: var(--fg2-splitter-hover-bg); }
.graph-note { margin: 0; padding: 10px 12px; color: var(--fg2-muted); }
.graph-note.is-error { color: var(--fg2-status-danger-fg); }
.graph-scroll { flex: 1; min-height: 0; padding: 6px 0 20px; overflow: hidden auto; }
/* Below the rows, where it stays while they are scrolled. */
.graph .graph-old { display: flex; flex: none; align-items: center; gap: 8px; height: 34px; padding: 0 14px; border: 0; border-top: 1px solid var(--fg2-line); background: var(--fg2-inset-bg); color: var(--fg2-muted); text-align: left; }
.graph .graph-old:hover { background: var(--fg2-splitter-hover-bg); color: var(--fg2-text); }
.graph .graph-old b { font-weight: 600; }
.graph-rows { position: relative; }
.graph-row { --row: transparent; position: absolute; left: 0; right: 0; display: flex; align-items: center; gap: 8px; box-sizing: border-box; padding: 0 10px 0 12px; background: var(--row); cursor: pointer; white-space: nowrap; }
.graph-row:hover { --row: var(--fg2-splitter-hover-bg); }
.graph-row.is-picked { --row: var(--fg2-selected, var(--fg2-splitter-active-bg)); }
.graph-row.is-merge_from { --row: var(--fg2-status-success-bg); box-shadow: inset 3px 0 var(--fg2-status-success-fg); }
.graph-row.is-merge_into { --row: var(--fg2-status-info-bg); box-shadow: inset 3px 0 var(--fg2-status-info-fg); }
.graph-row:has(.graph-title:focus-visible) { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
.graph-row.is-fresh { animation: graph-fresh 1.6s; }
@keyframes graph-fresh { 0%, 60% { background: var(--fg2-splitter-active-bg); } }
.graph-end { flex: none; box-sizing: border-box; padding: 1px 8px; overflow: hidden; text-overflow: ellipsis; border-radius: var(--fg2-theme-r, 6px); background: var(--fg2-status-success-fg); color: var(--fg2-bg); font-size: var(--fg2-fs-xs); font-weight: 750; }
.graph-end[data-end='merge_into'] { background: var(--fg2-status-info-fg); }
.graph-lines { flex: none; }
.is-dim .graph-lines > * { opacity: .38; }
.is-dim .graph-lines > .is-own { opacity: 1; stroke-width: 3.2; }
.is-dim .is-picked .graph-lines circle { opacity: 1; }
.graph-open { flex: none; width: 20px; height: 24px; padding: 0; border: 0; border-radius: var(--fg2-theme-r, 5px); background: none; }
.graph .graph-open { color: var(--fg2-muted); }
.graph button.graph-open:hover { background: var(--fg2-splitter-hover-bg); color: var(--fg2-text); }
.graph-state { display: inline-flex; flex: none; }
.graph-title { flex: 0 30 auto; height: 100%; padding: 0; border: 0; background: none; overflow: hidden; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.graph .graph-title { font-size: var(--fg2-fs-body); font-weight: 600; }
.graph .graph-title:focus-visible { outline: none; }
.graph .is-child .graph-title, .graph .is-plain .graph-title { color: var(--fg2-text-2); font-weight: 400; }
.graph .is-inner .graph-title { color: var(--fg2-muted-2); }
.graph-label { display: inline-flex; flex: none; align-items: center; gap: 4px; min-width: 46px; max-width: 156px; height: 22px; padding: 0 7px 0 5px; border: 1px solid; border-radius: var(--fg2-theme-r, 6px); }
.graph .graph-label { background: var(--fg2-status-success-bg); color: var(--fg2-status-success-fg); font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; font-size: var(--fg2-fs-xs); }
.graph .graph-label.is-base { background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.graph .graph-label.is-flow { background: color-mix(in srgb, var(--fg2-purple) 14%, transparent); color: color-mix(in srgb, var(--fg2-purple) 55%, var(--fg2-text)); font-weight: 600; }
.graph .graph-label.is-remote { border-style: var(--fg2-theme-solid, dashed); background: color-mix(in srgb, var(--fg2-muted) 14%, transparent); color: var(--fg2-text-2); }
/* A tinted label on the picked row's fill would leave its text too faint. */
:where(:root[data-flowgate-theme]) .graph .graph-row.is-picked .graph-label { background: var(--fg2-panel); }
.graph-label:hover { filter: brightness(1.25); }
.is-squeezed .graph-label { flex-shrink: 1; }
.graph-label-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.graph-more { display: inline-flex; flex: none; align-items: center; gap: 4px; overflow: hidden; color: var(--fg2-text-2); }
.graph-more-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.graph-gap { flex: 1; }
.graph-up { flex: none; color: var(--fg2-blue); font-size: var(--fg2-fs-body); font-weight: 800; }
.graph-up.is-down { color: var(--fg2-text-2); }
/* The icons take the place of the count and the time, and the wider of the two keeps it. Without the time it is theirs. */
.graph-side { display: inline-grid; flex: none; align-items: center; justify-items: end; color: var(--fg2-muted); }
.graph-facts, .graph-acts { display: flex; grid-area: 1 / 1; align-items: center; }
.graph-facts { gap: 8px; }
.graph-time { width: 82px; text-align: right; font-variant-numeric: tabular-nums; }
.graph-acts { gap: 3px; visibility: hidden; }
.graph-row:is(:hover, .is-picked, :focus-within) .graph-acts { visibility: visible; }
.graph-row:is(:hover, .is-picked, :focus-within) .graph-facts:not(:only-child) { visibility: hidden; }
.graph .graph-act { display: inline-grid; place-items: center; width: 28px; height: 26px; padding: 0; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-control-surface-flat); color: var(--fg2-control-fg); }
.graph .graph-act:hover { border-color: var(--fg2-control-hover-border); background: var(--fg2-splitter-hover-bg); }
/* Where a row has no place for them the icons lie over its end, in its own colour; they get narrower before they reach a label. */
.is-over .graph-side { position: absolute; top: 0; right: 0; bottom: 0; }
.is-over .graph-acts { height: 100%; padding: 0 4px 0 5px; background: linear-gradient(var(--row), var(--row)), var(--fg2-panel); }
.graph .is-over .graph-act { min-width: 0; overflow: hidden; }
/* The parts after the title stand closer; those before it stay, so that all titles begin at one place. */
.graph-row.is-tight { gap: 5px; padding-right: 4px; }
.is-tight :is(.graph-lines, .graph-open) { margin-right: 3px; }
@media (prefers-reduced-motion: reduce) {
  .graph-row.is-fresh { animation: none; }
}
/* The side columns open below the bar, so it keeps one line here: the view switch gives way first. */
@container (width < 802px) {
  .graph-bar { flex-wrap: nowrap; min-height: 42px; padding: 4px 10px; }
  .graph-modes { flex: 0 1 auto; min-width: 0; }
}
/* 32px buttons with a 44px high area, like the other Git buttons. */
html[data-device]:not([data-device='desktop']) .graph-icon { position: relative; width: 32px; height: 32px; }
html[data-device]:not([data-device='desktop']) .graph-icon::after { content: ''; position: absolute; inset: -6px; }
html[data-device]:not([data-device='desktop']) .graph-modes { overflow: visible; }
html[data-device]:not([data-device='desktop']) .graph-modes button { position: relative; height: 32px; }
html[data-device]:not([data-device='desktop']) .graph-modes button::after { content: ''; position: absolute; inset: -6px 0; }
html[data-device]:not([data-device='desktop']) .graph-open { width: 32px; height: 34px; }
html[data-device]:not([data-device='desktop']) .graph-act { height: 32px; }
html[data-device]:not([data-device='desktop']) .graph .graph-old { height: 44px; }
</style>
