<template>
  <form
    ref="box"
    class="popup"
    :class="{ 'is-menu': isMenu, 'is-long': isLong, 'is-sheet': sheet }"
    :role="isMenu ? 'menu' : 'dialog'"
    :aria-label="title"
    tabindex="-1"
    :style="sheet ? undefined : { left: `${spot.left}px`, top: `${spot.top}px` }"
    :data-popup="view.kind"
    data-test="station-popup"
    @submit.prevent="submit"
    @keydown.up="step"
    @keydown.down="step"
  >
    <template v-if="view.kind === 'menu'">
      <template v-for="{ op, blocked, count: amount, line } in rows" :key="op">
        <hr v-if="line" />
        <CopyButton v-if="op === 'copy'" role="menuitem" data-op="copy" :text="pickedCommit" :label="labelOf(op)" :done-label="labelOf(op)" :failed-label="word('copy_failed')" @copied="(done) => done && emit('copied', pickedCommit.slice(0, 7))">
          <template #default="{ state }"><GitIcon name="copy" /><span aria-live="polite">{{ state === 'failed' ? word('copy_failed') : labelOf(op) }}</span></template>
        </CopyButton>
        <button v-else type="button" role="menuitem" :class="{ 'is-danger': op === 'delete' }" :disabled="(busy && op !== 'open_flow') || blocked !== null" :data-op="op" @click="emit('act', op, view.pick)">
          <GitIcon :name="OP_ICONS[op]" /><span>{{ labelOf(op) }}<small v-if="blocked && blocked !== 'no_commits'">{{ blockedText({ blocked, count: amount }, t, te) }}</small></span>
        </button>
      </template>
    </template>
    <template v-else-if="view.kind === 'base'">
      <button v-for="item in history?.baseChoices ?? []" :key="item" type="button" role="menuitemradio" :class="{ 'is-current': item === history?.base.branch }" :aria-checked="item === history?.base.branch" :title="item" :data-base="item" @click="emit('base', item)">
        <GitIcon :name="item === history?.base.branch ? 'ok' : 'git'" /><span class="popup-name">{{ item }}</span>
      </button>
    </template>
    <template v-else>
      <header data-test="popup-head" @pointerdown="drag"><b>{{ title }}</b><button type="button" class="popup-icon" :title="word('close')" :aria-label="word('close')" data-test="popup-close" @click="emit('close')"><GitIcon name="x" /></button></header>
      <div class="popup-body">
        <template v-if="view.kind === 'create'">
          <label>{{ word('name') }}<input v-model="name" type="text" placeholder="fix/login" autocomplete="off" spellcheck="false" :aria-invalid="!!stop" :disabled="busy" data-test="branch-name" /></label>
          <label>{{ word('source') }}<select v-model="source" :disabled="busy" data-test="branch-source"><option v-for="item in sources" :key="item.name" :value="item.name">{{ item.text }}</option></select></label>
        </template>

        <template v-else-if="view.kind === 'merge'">
          <div class="popup-pair">
            <b data-test="merge-branch">{{ view.branch }}</b>
            <span><i aria-hidden="true">↔</i><select v-model="other" :aria-label="word('choose')" :disabled="busy" data-test="merge-other"><option value="" disabled>{{ word('choose') }}</option><option v-for="item in others" :key="item.name" :value="item.name">{{ item.text }}</option></select></span>
          </div>
          <fieldset v-if="ways.length">
            <legend>{{ word('merge_way') }}</legend>
            <label v-for="row in ways" :key="row.id" class="popup-way" :class="{ 'is-on': way === row.id, 'is-empty': row.count === 0 }" :data-way="row.id">
              <input v-model="way" type="radio" name="merge-way" :value="row.id" :disabled="busy || row.count === 0" />
              <span class="popup-route">
                <span class="popup-from">{{ row.source }}</span>
                <span class="popup-to"><b>→&nbsp;{{ row.target }}</b><small v-if="row.count" data-test="merge-count">{{ t('gui.git.station.commits', { n: row.count }) }}</small></span>
                <small v-if="row.count === 0" class="popup-none">{{ word('merge_stop.empty') }}</small>
              </span>
            </label>
          </fieldset>
          <label v-if="remote && chosen" class="popup-check"><input v-model="push" type="checkbox" :disabled="busy" data-test="merge-push" />{{ word('with_push') }}<small v-if="backlog" data-test="merge-backlog">{{ t('gui.git.station.backlog', { n: backlog }) }}</small></label>
        </template>

        <template v-else-if="view.kind === 'delete'">
          <p class="popup-code">{{ view.branch.name }}</p>
        </template>

        <template v-else-if="view.kind === 'push'">
          <p class="popup-code">{{ t('gui.git.station.to_remote', { name: history?.projectBase.branch ?? '' }) }}</p>
          <ul v-if="pushed.length" class="popup-list" tabindex="0" data-test="push-list"><li v-for="commit in pushed" :key="commit.sha" :title="commit.title">{{ commit.title }}</li></ul>
        </template>

        <p v-else-if="view.kind === 'abort'" class="popup-code">{{ view.merge.source }} → {{ view.merge.target }}</p>

        <p v-else-if="view.kind === 'behind'" role="alert"><span v-if="view.ahead !== null">↑ {{ view.ahead }}</span> <span>↓ {{ view.behind }}</span> {{ word('cannot_fetch') }}</p>

        <p v-if="error" class="popup-error" role="alert" data-test="popup-error">{{ error }}</p>
        <footer v-if="submitOp">
          <span class="popup-stop" :class="{ 'is-error': view.kind === 'create' }" :title="stop || note || undefined" aria-live="polite" data-test="popup-stop">{{ stop || note }}</span>
          <button type="submit" :class="DANGERS.includes(submitOp) ? 'is-sure' : 'is-go'" :disabled="busy || !request || !!stop" data-test="popup-submit"><GitIcon :name="OP_ICONS[submitOp]" />{{ submitText }}</button>
        </footer>
      </div>
    </template>
  </form>
</template>

<script setup lang="ts">
// The Git station's small window: the menu of a pick, and what each action asks before it runs. The window sends the
// requests; this part only collects them. It is made anew for every view. All but the menu can be moved by their title.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import CopyButton from '../../components/ui/CopyButton.vue'
import GitIcon from './GitIcon.vue'
import { baseOf, blockedText, canMerge, commitsBetween, flowOfPick, followPointer, isMerging, nameError, OP_ICONS, opLabel, unpushedCommits, zoomOf, type MergeEnds, type PickAction, type PopupPlace, type StationOp, type StationPopup, type StationRequest } from './stationBranches'
import { commitTitle, flowTitle, type StationPick } from './stationGraph'
import type { StationBranch, StationHistory, StationMerge } from './stationWire'

const props = defineProps<{
  view: StationPopup
  place: PopupPlace
  /** It comes up from the bottom of the station, as wide as that, and stays there: a phone. */
  sheet: boolean
  /** The menu's rows. */
  actions: readonly PickAction[]
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  history: StationHistory | null
  /** The project has an origin. */
  remote: boolean
  busy: boolean
  /** The server's refusal of what this window sent. */
  error: string
}>()
const emit = defineEmits<{
  /** A row of the menu. */
  act: [op: StationOp, pick: StationPick]
  /** The menu put the commit's number on the clipboard; this is the number as it is shown. */
  copied: [sha: string]
  /** A branch was chosen as the base. */
  base: [name: string]
  run: [request: StationRequest]
  /** The two branches of a merge in its chosen direction; null while that is not chosen. */
  ends: [ends: MergeEnds | null]
  close: []
}>()

const DANGERS: readonly string[] = ['delete', 'abort']
const SYNC: readonly StationOp[] = ['fetch', 'push']

const { t, te } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const isMenu = computed(() => props.view.kind === 'menu' || props.view.kind === 'base')
/** The name of the chosen base; the project's until the history is read. */
const baseName = computed(() => props.history?.base.branch ?? baseOf(props.branches)?.name)

// ── The menu ──
const pickedCommit = computed(() => (props.view.kind === 'menu' && props.view.pick.kind !== 'branch' ? props.view.pick.sha ?? '' : ''))
/** A line stands before the delete and before what is done with origin. */
const rows = computed(() => props.actions.map((action, at) => ({
  ...action,
  line: at > 0 && (action.op === 'delete' || (SYNC.includes(action.op) && !SYNC.includes(props.actions[at - 1]!.op))),
})))
const labelOf = (op: StationOp): string => (props.view.kind === 'menu' ? opLabel(op, props.view.pick, props.history, word) : '')

const title = computed(() => {
  const { view } = props
  if (view.kind === 'base') return word('base_branch')
  if (view.kind !== 'menu') {
    const kind = view.kind === 'refused' ? view.op : view.kind
    return word(kind === 'behind' ? 'fetch' : kind === 'delete' ? 'delete_title' : kind)
  }
  if (view.pick.kind === 'branch') return view.pick.name
  const flow = view.pick.kind === 'flow' ? flowOfPick(view.pick, props.history) : null
  return flow ? flowTitle(flow) : pickedCommit.value.slice(0, 7)
})

// ── What is asked ──
const name = ref('')
const source = ref(props.view.kind === 'create' ? props.view.from : '')
/** The other side of a merge, and which way it goes: `out` from the branch it was opened on, `in` into it. */
const other = ref(props.view.kind === 'merge' ? props.view.other : '')
const way = ref<'' | 'out' | 'in'>('')
const push = ref(false)
const sources = computed(() => props.branches
  .filter((branch) => (props.view.kind === 'merge' ? canMerge(branch) : branch.canBeSource))
  .map((branch) => ({ name: branch.name, text: branch.name === baseName.value ? t('gui.git.station.base_mark', { name: branch.name }) : branch.name })))
const isSource = (wanted: string): boolean => sources.value.some((item) => item.name === wanted)
const others = computed(() => {
  const { view } = props
  return view.kind === 'merge' ? sources.value.filter((item) => item.name !== view.branch) : []
})
/** Both directions, each with its commits; `count` is null when the pages read so far cannot tell. */
const ways = computed(() => {
  const { view } = props
  if (view.kind !== 'merge' || !isSource(other.value)) return []
  return ([['out', view.branch, other.value], ['in', other.value, view.branch]] as const)
    .map(([id, from, to]) => ({ id, source: from, target: to, count: commitsBetween(props.history, from, to) }))
})
const chosen = computed(() => ways.value.find((row) => row.id === way.value) ?? null)
/** Long names: a wider window, and the receiving name on its own line. */
const isLong = computed(() => props.view.kind === 'merge' && (props.view.branch + other.value).length > 24)
/** The chosen base or the project's, when the merge goes into one of them. */
const into = computed(() => [props.history?.projectBase, props.history?.base].find((base) => base?.branch === chosen.value?.target) ?? null)
/** Its own commits that a push of the merge takes along. */
const backlog = computed(() => (push.value ? into.value?.ahead ?? 0 : 0))
if (props.view.kind === 'merge') {
  watch(other, () => { way.value = '' })
  watch(way, () => { push.value = false })
  // A direction that has nothing left to bring after a new read is no longer chosen.
  watch(() => chosen.value?.count, (amount) => { if (amount === 0) way.value = '' })
  watch(chosen, (row) => emit('ends', row ? { source: row.source, target: row.target } : null), { immediate: true })
}
const pushed = computed(() => {
  const { view, history } = props
  if (view.kind !== 'push' || !history) return []
  return unpushedCommits(history).map((commit) => ({ sha: commit.sha, title: commitTitle(history, commit, (branch) => t('gui.git.station.merged_branch', { name: branch })) }))
})

/** Why it cannot run as it is filled in. */
const stop = computed(() => {
  if (props.view.kind === 'create') {
    const code = name.value.trim() ? nameError(name.value.trim(), props.branches) : null
    return code ? word(`error.${code}`) : ''
  }
  if (props.view.kind !== 'merge') return ''
  const { branch } = props.view
  if (!isSource(branch) || !isSource(other.value)) return word('merge_stop.choose')
  if ([branch, other.value].some((name) => isMerging(props.merges, name))) return word('merge_stop.held')
  if (ways.value.every((row) => row.count === 0)) return word('merge_stop.empty')
  if (!chosen.value) return word('merge_stop.way')
  if (chosen.value.count === 0) return word('merge_stop.empty')
  // The server refuses a branch that has parted from origin. Only the project's base can be fetched.
  if (!props.remote || !into.value?.ahead || !into.value.behind) return ''
  return word(chosen.value.target === props.history?.projectBase.branch ? 'merge_stop.behind' : 'error.branch_merge_target_diverged')
})
/** What to know before it runs, in the place of the reason. */
const note = computed(() => (props.view.kind === 'delete' && props.view.branch.hasRemote ? word('remote_stays') : ''))
const submitOp = computed(() => {
  const { kind } = props.view
  return kind === 'menu' || kind === 'base' || kind === 'behind' || kind === 'refused' ? null : kind
})
const submitText = computed(() => {
  const ahead = props.history?.projectBase.ahead
  if (submitOp.value === 'push' && ahead) return t('gui.git.station.push_count', { n: ahead })
  return submitOp.value ? word(submitOp.value === 'create' ? 'make' : submitOp.value) : ''
})
const request = computed((): StationRequest | null => {
  const { view } = props
  switch (view.kind) {
    case 'create': return name.value.trim() && isSource(source.value) ? { op: 'create', name: name.value.trim(), source: source.value } : null
    case 'merge': {
      const row = chosen.value
      return row && isSource(row.source) && isSource(row.target) ? { op: 'merge', source: row.source, target: row.target, push: push.value && props.remote } : null
    }
    case 'delete': return { op: 'delete', name: view.branch.name }
    case 'abort': return { op: 'abort', merge: view.merge }
    case 'push': return { op: 'push' }
    default: return null
  }
})
function submit(): void {
  if (props.busy || stop.value || !request.value) return
  // The pressed button goes off while the request runs, which would drop the focus out of this window.
  box.value?.focus({ preventScroll: true })
  emit('run', request.value)
}

// ── Its place: under the button, above it when there is no room, always inside the station ──
/** This window; its parent is the station. */
const box = ref<HTMLElement | null>(null)
const spot = ref({ left: props.place.left, top: props.place.bottom + 6 })
/** Moved by hand: from then on it only stays inside. */
let moved = false
function within(left: number, top: number, edge: number): { left: number; top: number } {
  const area = box.value?.parentElement
  if (!box.value || !area) return { left, top }
  const { offsetWidth: width, offsetHeight: height } = box.value
  return { left: Math.max(edge, Math.min(left, area.clientWidth - width - edge)), top: Math.max(edge, Math.min(top, area.clientHeight - height - edge)) }
}
function fit(): void {
  const area = box.value?.parentElement
  if (!box.value || !area || props.sheet) return
  if (moved) {
    spot.value = within(spot.value.left, spot.value.top, 0)
    return
  }
  const { offsetHeight: height } = box.value
  const { left, top, bottom } = props.place
  const under = bottom + 6
  const over = top - height - 6
  spot.value = within(left, under + height <= area.clientHeight - 8 || over < 8 ? under : over, 8)
}
let stopDrag: (() => void) | null = null
function drag(event: PointerEvent): void {
  const area = box.value?.parentElement
  if (props.sheet || event.button || !area || (event.target as Element).closest('button')) return
  const from = { ...spot.value }
  stopDrag?.()
  stopDrag = followPointer(event, zoomOf(area), (x, y) => {
    moved = true
    spot.value = within(from.left + x, from.top + y, 0)
  })
}
let resized: ResizeObserver | null = null
onMounted(() => {
  fit()
  // The station may get smaller while this is open.
  const area = box.value?.parentElement
  if (area && typeof ResizeObserver !== 'undefined') {
    resized = new ResizeObserver(fit)
    resized.observe(area)
  }
  // A confirmation takes the focus itself, so that Enter does not run it at once.
  const first = ['menu', 'base', 'create', 'merge'].includes(props.view.kind) ? box.value?.querySelector<HTMLElement>('[aria-checked=true]') ?? box.value?.querySelector<HTMLElement>('[role^=menuitem]:not(:disabled), input, select') : null
  ;(first ?? box.value)?.focus({ preventScroll: true })
})
onBeforeUnmount(() => { stopDrag?.(); resized?.disconnect() })
watch([ways, chosen, isLong, backlog, stop, pushed, () => props.actions, () => props.error, () => props.view], () => { void nextTick(fit) })
/** Up and down go through the menu's rows. */
function step(event: KeyboardEvent): void {
  if (!isMenu.value) return
  const items = [...(box.value?.querySelectorAll<HTMLElement>('[role^=menuitem]:not(:disabled)') ?? [])]
  if (!items.length) return
  event.preventDefault()
  const at = items.findIndex((item) => item === event.target)
  const next = event.key === 'ArrowDown' ? at + 1 : at < 0 ? -1 : at - 1
  items[(next + items.length) % items.length]?.focus()
}
</script>

<style scoped>
.popup { position: absolute; z-index: 3; box-sizing: border-box; width: min(324px, calc(100% - 16px)); max-height: calc(100% - 16px); border: 1px solid var(--fg2-status-info-border); border-radius: var(--fg2-overlay-radius); background: var(--fg2-panel); color: var(--fg2-text); box-shadow: var(--fg2-overlay-shadow), 0 0 0 4px var(--fg2-status-info-bg); overflow: auto; outline: none; animation: popup-in .12s ease-out; }
@keyframes popup-in { from { opacity: 0; transform: translateY(-5px); } }
@media (prefers-reduced-motion: reduce) { .popup { animation: none; } }
.popup header { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; justify-content: space-between; height: 42px; padding: 0 6px 0 14px; border-bottom: 1px solid var(--fg2-line-strong); background: var(--fg2-panel); cursor: move; touch-action: none; user-select: none; }
.popup-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 11px; padding: 13px 14px; }
.popup p { margin: 0; color: var(--fg2-text-2); overflow-wrap: anywhere; }
.popup p[role='alert'], .popup .popup-error, .popup-stop.is-error { color: var(--fg2-status-danger-fg); }
.popup .popup-code { color: var(--fg2-text); font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; font-weight: 700; }
.popup label { display: grid; gap: 5px; color: var(--fg2-text-2); font-weight: 650; }
.popup label.popup-check { display: flex; align-items: center; gap: 9px; color: var(--fg2-text); font-weight: 400; }
.popup-check small { margin-left: auto; }
.popup small { font-size: var(--fg2-theme-fs-xs, smaller); color: var(--fg2-status-warning-fg); }
.popup input[type='text'], .popup select { box-sizing: border-box; width: 100%; min-width: 0; height: 36px; padding: 0 11px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius); background: var(--fg2-control-surface-flat); color: var(--fg2-text); font: inherit; font-weight: 500; }
.popup input::placeholder { color: var(--fg2-muted-2); }
.popup select option { background: var(--fg2-panel); color: var(--fg2-text); }
.popup-pair { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; }
.popup-pair > b, .popup-route b, .popup-from { min-width: 0; overflow-wrap: anywhere; font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; font-weight: 650; }
.popup-pair > span { display: flex; flex: 1 1 170px; align-items: center; gap: 10px; min-width: 0; color: var(--fg2-text-2); }
.popup-pair i { font-style: normal; }
/* A closed field has one line: a longer name ends in dots, and the directions below show all of it. */
.popup-pair select { flex: 1; text-overflow: ellipsis; }
.popup fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
.popup legend { margin-bottom: 6px; padding: 0; color: var(--fg2-text-2); font-weight: 650; }
.popup label.popup-way { display: flex; align-items: flex-start; gap: 9px; padding: 8px 10px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius); background: var(--fg2-control-surface-flat); font-weight: 400; cursor: pointer; }
.popup label.popup-way + label.popup-way { margin-top: 6px; }
.popup label.popup-way.is-on { border-color: var(--fg2-status-info-border); background: var(--fg2-status-info-bg); }
.popup label.popup-way.is-empty { opacity: .6; cursor: default; }
.popup-way input { flex: none; margin: 2px 0 0; }
/* The sending name is grey and the arrow with the receiving name blue; the line breaks before the arrow only. */
.popup-route, .popup-to { display: flex; flex-wrap: wrap; gap: 1px 8px; min-width: 0; }
.popup-route { flex: 1; }
.popup-to { flex: 1 1 auto; }
.popup-from { color: var(--fg2-muted); }
.popup-to b { color: var(--fg2-status-info-fg); }
.popup .popup-way small { margin-left: auto; color: var(--fg2-text-2); white-space: nowrap; }
.popup .popup-way small.popup-none { flex-basis: 100%; color: var(--fg2-status-warning-fg); white-space: normal; }
.popup.is-long { width: min(440px, calc(100% - 16px)); }
.popup.is-long .popup-route { flex-direction: column; flex-wrap: nowrap; }
.popup-list { max-height: 180px; margin: 0; padding: 0; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-lg); list-style: none; overflow: auto; }
.popup-list li { padding: 7px 10px; color: var(--fg2-text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.popup-list li + li { border-top: 1px solid var(--fg2-line); }
.popup footer { display: flex; align-items: center; gap: 7px; }
/* Always one line across: it gives way to the button and is cut short, never broken. */
.popup-stop { flex: 1; min-width: 0; color: var(--fg2-status-warning-fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.popup button { display: inline-flex; flex: none; align-items: center; justify-content: center; gap: 6px; height: 34px; padding: 0 12px 0 9px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius); background: none; color: inherit; font: inherit; font-weight: 650; white-space: nowrap; cursor: pointer; }
.popup button:disabled { opacity: var(--fg2-control-disabled-opacity-strong); cursor: default; }
.popup button:focus-visible, .popup input:focus-visible, .popup select:focus-visible, .popup-list:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
.popup button.is-go { border-color: var(--fg2-blue); background: color-mix(in srgb, var(--fg2-blue) 70%, var(--fg2-bg)); color: var(--fg2-on-blue, var(--fg2-text)); }
.popup button.is-sure { border-color: var(--fg2-status-danger-fg); background: var(--fg2-status-danger-border); color: var(--fg2-text); }
.popup button.popup-icon { width: 30px; height: 30px; padding: 0; border-color: transparent; }
.popup button.popup-icon.is-boxed { border-color: var(--fg2-line-strong); background: var(--fg2-control-surface-flat); }
.popup button.popup-icon:hover:not(:disabled) { background: var(--fg2-splitter-hover-bg); }
.popup.is-menu { width: min(236px, calc(100% - 16px)); padding: 6px; }
.popup.is-menu hr { margin: 5px 4px; border: 0; border-top: 1px solid var(--fg2-line-strong); }
.popup.is-menu button { justify-content: flex-start; gap: 10px; width: 100%; height: auto; min-height: 36px; padding: 5px 10px; border: 0; border-radius: var(--fg2-control-radius-sm); background: none; color: inherit; font-weight: 400; text-align: left; white-space: normal; }
.popup.is-menu button :deep(.ui-btn-content) { gap: 10px; }
.popup.is-menu button:hover:not(:disabled) { background: var(--fg2-splitter-hover-bg); }
.popup.is-menu button.is-danger { color: var(--fg2-status-danger-fg); }
.popup.is-menu button.is-current { background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.popup-name { min-width: 0; overflow: hidden; font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; text-overflow: ellipsis; white-space: nowrap; }
.popup.is-menu small { display: block; }
/* A field 44px high, the buttons with a 44px area. */
html[data-device]:not([data-device='desktop']) .popup input[type='text'],
html[data-device]:not([data-device='desktop']) .popup select { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .popup label.popup-way { min-height:46px; align-items:center }
html[data-device]:not([data-device='desktop']) .popup-way input { margin:0 }
html[data-device]:not([data-device='desktop']) .popup .popup-icon,
html[data-device]:not([data-device='desktop']) .popup footer button { position: relative; min-width: 32px; min-height: 32px; }
html[data-device]:not([data-device='desktop']) .popup .popup-icon::after,
html[data-device]:not([data-device='desktop']) .popup footer button::after { content: ''; position: absolute; top: 50%; left: 50%; width: max(100%, 44px); height: 44px; transform: translate(-50%, -50%); }
/* A phone's: along the bottom edge. The fields and buttons have one height, over the touch size above. */
.popup.is-sheet { right: 0; bottom: 0; left: 0; width: auto; border-width: 1px 0 0; border-radius: var(--fg2-theme-r-box, 14px) var(--fg2-theme-r-box, 14px) 0 0; }
.popup.is-sheet header { cursor: default; touch-action: auto; }
.popup.is-sheet footer button { height: 42px; }
.popup.is-sheet.is-menu button { min-height: 46px; }
html[data-device] .popup.is-sheet input[type='text'],
html[data-device] .popup.is-sheet select { height: 42px; min-height: 0; font-size: 16px; }
</style>
