<template>
  <form
    ref="box"
    class="popup"
    :class="{ 'is-menu': view.kind === 'menu' }"
    :role="view.kind === 'menu' ? 'menu' : 'dialog'"
    :aria-label="title"
    tabindex="-1"
    :style="{ left: `${spot.left}px`, top: `${spot.top}px` }"
    :data-popup="view.kind"
    data-test="station-popup"
    @submit.prevent="submit"
    @keydown.up="step"
    @keydown.down="step"
  >
    <template v-if="view.kind === 'menu'">
      <button v-for="{ op, blocked } in actions" :key="op" type="button" role="menuitem" :class="{ 'is-danger': op === 'delete' }" :disabled="busy || blocked !== null" :data-op="op" @click="emit('act', op, view.branch)">
        <GitIcon :name="OP_ICONS[op]" /><span>{{ word(op) }}<small v-if="blocked">{{ blockedText(blocked) }}</small></span>
      </button>
    </template>
    <template v-else>
      <header><b>{{ title }}</b><button type="button" class="popup-close" :title="word('close')" :aria-label="word('close')" data-test="popup-close" @click="emit('close')"><GitIcon name="x" /></button></header>

      <template v-if="view.kind === 'create'">
        <label>{{ word('name') }}<input v-model="name" type="text" autocomplete="off" spellcheck="false" :disabled="busy" data-test="branch-name" /></label>
        <label>{{ word('source') }}<select v-model="source" :disabled="busy" data-test="branch-source"><option v-for="item in sources" :key="item" :value="item">{{ item }}</option></select></label>
      </template>

      <template v-else-if="view.kind === 'merge'">
        <label>{{ word('merge_from') }}<select v-model="source" :disabled="busy" data-test="merge-source"><option value="" disabled>{{ word('choose') }}</option><option v-for="item in sources" :key="item" :value="item" :disabled="item === target">{{ item }}</option></select></label>
        <label>{{ word('merge_into') }}<select v-model="target" :disabled="busy" data-test="merge-target"><option value="" disabled>{{ word('choose') }}</option><option v-for="item in sources" :key="item" :value="item" :disabled="item === source">{{ item }}</option></select></label>
        <p v-if="count !== null" data-test="merge-count">{{ t('gui.git.station.commits', { n: count }) }}</p>
        <label v-if="remote" class="popup-check"><input v-model="push" type="checkbox" :disabled="busy" data-test="merge-push" />{{ word('with_push') }}<small v-if="backlog" data-test="merge-backlog">{{ t('gui.git.station.backlog', { n: backlog }) }}</small></label>
      </template>

      <template v-else-if="view.kind === 'delete'">
        <p class="popup-code">{{ view.branch.name }}</p>
        <p v-if="view.branch.hasRemote" data-test="remote-stays">{{ word('remote_stays') }}</p>
      </template>

      <template v-else-if="view.kind === 'push'">
        <p class="popup-code">{{ history?.base.branch }}</p>
        <p v-if="history?.base.ahead != null" data-test="push-count">{{ t('gui.git.station.commits', { n: history.base.ahead }) }}</p>
      </template>

      <p v-else-if="view.kind === 'abort'" class="popup-code">{{ view.merge.source }} → {{ view.merge.target }}</p>

      <p v-else-if="view.kind === 'behind'" role="alert"><span v-if="view.ahead !== null">↑ {{ view.ahead }}</span> <span>↓ {{ view.behind }}</span> {{ word('cannot_fetch') }}</p>

      <p v-if="error || stop" class="popup-error" :role="error ? 'alert' : undefined" data-test="popup-error">{{ error || blockedText(stop) }}</p>
      <footer v-if="submitOp"><button type="submit" :class="DANGERS.includes(submitOp) ? 'is-danger' : 'is-go'" :disabled="busy || !request || !!stop" data-test="popup-submit"><GitIcon :name="OP_ICONS[submitOp]" />{{ word(submitOp === 'create' ? 'make' : submitOp) }}</button></footer>
    </template>
  </form>
</template>

<script setup lang="ts">
// The Git station's small window beside the pressed button: the menu of a branch, and what each action asks before it
// runs. The window sends the requests; this part only collects them. It is made anew for every view.
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon from './GitIcon.vue'
import { blockedKey, canMerge, commitsBetween, isMerging, OP_ICONS, type BranchAction, type BranchOp, type MergeEnds, type PopupPlace, type StationPopup, type StationRequest } from './stationBranches'
import type { StationBranch, StationHistory, StationMerge } from './stationWire'

const props = defineProps<{
  view: StationPopup
  place: PopupPlace
  /** The menu's rows. */
  actions: readonly BranchAction[]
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
  act: [op: BranchOp, branch: StationBranch]
  run: [request: StationRequest]
  /** The two branches chosen for a merge. */
  ends: [ends: MergeEnds]
  close: []
}>()

const DANGERS: readonly string[] = ['delete', 'abort']

const { t, te } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)
const blockedText = (code: string): string => t(blockedKey(code, te))

const title = computed(() => {
  const { view } = props
  if (view.kind === 'menu') return view.branch.name
  return word(view.kind === 'behind' ? 'fetch' : view.kind === 'refused' ? view.op : view.kind)
})

const name = ref('')
const source = ref(props.view.kind === 'create' ? props.view.from : props.view.kind === 'merge' ? props.view.source : '')
const target = ref(props.view.kind === 'merge' ? props.view.target : '')
const push = ref(false)
const sources = computed(() => props.branches.filter((branch) => (props.view.kind === 'merge' ? canMerge(branch) : branch.canBeSource)).map((branch) => branch.name))
const count = computed(() => (props.view.kind === 'merge' && source.value && target.value ? commitsBetween(props.history, source.value, target.value) : null))
/** The base's own commits that a push of the merge takes along. */
const backlog = computed(() => (push.value && target.value === props.history?.base.branch ? props.history.base.ahead ?? 0 : 0))
if (props.view.kind === 'merge') watch([source, target], () => emit('ends', { source: source.value, target: target.value }), { immediate: true })

/** Why the merge cannot run as chosen. */
const stop = computed(() => {
  if (props.view.kind !== 'merge' || !source.value || !target.value) return ''
  return isMerging(props.merges, target.value) ? 'branch_in_use' : count.value === 0 ? 'no_commits' : ''
})
const submitOp = computed(() => {
  const { kind } = props.view
  return kind === 'menu' || kind === 'behind' || kind === 'refused' ? null : kind
})
const request = computed((): StationRequest | null => {
  const { view } = props
  switch (view.kind) {
    case 'create': return name.value.trim() && source.value ? { op: 'create', name: name.value.trim(), source: source.value } : null
    case 'merge': return source.value && target.value && source.value !== target.value ? { op: 'merge', source: source.value, target: target.value, push: push.value && props.remote } : null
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
const box = ref<HTMLElement | null>(null)
const spot = ref({ left: props.place.left, top: props.place.bottom + 6 })
function fit(): void {
  const element = box.value
  const area = element?.offsetParent
  if (!element || !area) return
  const { offsetWidth: width, offsetHeight: height } = element
  const { left, top, bottom } = props.place
  const under = bottom + 6
  const over = top - height - 6
  const wanted = under + height <= area.clientHeight - 8 ? under : over >= 8 ? over : area.clientHeight - height - 8
  spot.value = { left: Math.max(8, Math.min(left, area.clientWidth - width - 8)), top: Math.max(8, wanted) }
}
onMounted(() => {
  fit()
  // A confirmation takes the focus itself, so that Enter does not run it at once.
  const first = ['menu', 'create', 'merge'].includes(props.view.kind) ? box.value?.querySelector<HTMLElement>('[role=menuitem]:not(:disabled), input, select') : null
  ;(first ?? box.value)?.focus({ preventScroll: true })
})
watch([count, backlog, stop, () => props.error, () => props.view], () => { void nextTick(fit) })
/** Up and down go through the menu's rows. */
function step(event: KeyboardEvent): void {
  if (props.view.kind !== 'menu') return
  const rows = [...(box.value?.querySelectorAll<HTMLElement>('[role=menuitem]:not(:disabled)') ?? [])]
  if (!rows.length) return
  event.preventDefault()
  const at = rows.findIndex((row) => row === event.target)
  const next = event.key === 'ArrowDown' ? at + 1 : at < 0 ? -1 : at - 1
  rows[(next + rows.length) % rows.length]?.focus()
}
</script>

<style scoped>
.popup { position: absolute; z-index: 3; display: grid; gap: 10px; box-sizing: border-box; width: min(300px, calc(100% - 16px)); max-height: calc(100% - 16px); padding: 10px 12px 12px; border: 1px solid var(--fg2-status-info-border); border-radius: var(--fg2-overlay-radius); background: var(--fg2-panel); color: var(--fg2-text); box-shadow: var(--fg2-overlay-shadow); overflow: auto; outline: none; }
.popup header, .popup footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.popup footer { justify-content: flex-end; }
.popup p { margin: 0; color: var(--fg2-text-2); overflow-wrap: anywhere; }
.popup p[role='alert'], .popup .popup-error { color: var(--fg2-status-danger-fg); }
.popup .popup-code { color: var(--fg2-text); font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; }
.popup label { display: grid; gap: 4px; color: var(--fg2-muted); }
.popup label.popup-check { display: flex; align-items: center; gap: 7px; color: var(--fg2-text-2); }
.popup small { color: var(--fg2-status-warning-fg); }
.popup input[type='text'], .popup select { box-sizing: border-box; width: 100%; min-width: 0; height: 32px; padding: 0 8px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-control-surface-flat); color: var(--fg2-control-fg); font: inherit; }
.popup select option { background: var(--fg2-panel); color: var(--fg2-text); }
.popup button { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 11px 0 8px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: none; color: inherit; font: inherit; cursor: pointer; }
.popup button:disabled { opacity: var(--fg2-control-disabled-opacity-strong); cursor: default; }
.popup button:focus-visible, .popup input:focus-visible, .popup select:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
.popup button.is-go { border-color: var(--fg2-status-info-border); background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); }
.popup button.is-danger { border-color: var(--fg2-status-danger-border); background: var(--fg2-status-danger-bg); color: var(--fg2-status-danger-fg); }
.popup button.popup-close { justify-content: center; width: 28px; height: 28px; padding: 0; border: 0; color: var(--fg2-muted); }
.popup.is-menu { gap: 0; width: min(220px, calc(100% - 16px)); padding: 5px; }
.popup.is-menu button { width: 100%; height: auto; min-height: 32px; padding: 4px 9px; border: 0; background: none; text-align: left; }
.popup.is-menu button:hover:not(:disabled) { background: var(--fg2-splitter-hover-bg); }
.popup.is-menu small { display: block; }
/* A field 44px high, the buttons 32px with a 44px area, the menu's rows 36px. */
html[data-device]:not([data-device='desktop']) .popup input[type='text'],
html[data-device]:not([data-device='desktop']) .popup select { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .popup button { position: relative; min-height: 32px; }
html[data-device]:not([data-device='desktop']) .popup header button::after,
html[data-device]:not([data-device='desktop']) .popup footer button::after { content: ''; position: absolute; top: 50%; left: 50%; width: max(100%, 44px); height: 44px; transform: translate(-50%, -50%); }
html[data-device]:not([data-device='desktop']) .popup.is-menu button { min-height: 36px; }
</style>
