<template>
  <ModelessShell ref="shell" :open="open" :close-on-escape="!popup" :minimized="minimized" :fill-screen="filled" :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="360" :min-height="280" kind-color="#52b788" @update:minimized="minimized = $event" @close="emit('close')">
    <template #header>{{ word('title') }}</template>
    <template #actions>
      <IconButton v-if="!minimized" class="station-fill" :label="word(filled ? 'unfill' : 'fill')" :title="word(filled ? 'unfill' : 'fill')" size="sm" data-modeless-action="fill" data-test="station-fill" @mousedown.stop @click="filled = !filled"><GitIcon :name="filled ? 'shrink' : 'grow'" /></IconButton>
    </template>
    <section ref="station" class="station" tabindex="-1" data-test="git-station" @click.capture="onClick" @keydown.esc="onEscape">
      <GitStationPhone
        v-if="phone"
        ref="pages"
        :key="projectId ?? ''"
        :pick="pick"
        :history="history"
        :branches="branches"
        :merges="merges"
        :stopped="stopped"
        :sync="sync"
        :remote="remote"
        :loading="loading"
        :list-error="listError"
        :history-error="historyError"
        :refreshing="refreshing"
        :loading-more="reads === 'more'"
        :can-create="rights.edit && !!createFrom"
        :can-abort="rights.merge"
        :busy="busy"
        :actions-of="actionsOf"
        @choose="chooseRow"
        @create="(button: HTMLElement) => show({ kind: 'create', from: createFrom }, button)"
        @sync="actOnBase"
        @abort="(merge: StationMerge, button: HTMLElement) => show({ kind: 'abort', merge }, button)"
        @refresh="refresh"
        @more="readMore"
        @retry="read(failedCursor)"
        @pick="reveal"
        @pick-act="act"
        @pick-menu="openMenu"
        @copied="sayCopied"
        @back="goBack"
      />
      <div v-else ref="columns" class="station-columns" :style="{ '--station-left': `${shown.left}px`, '--station-right': `${shown.right}px` }" :data-side="side" data-test="station-columns">
        <GitStationBranches
          class="station-left"
          :branches="branches"
          :merges="merges"
          :history="history"
          :pick="pick"
          :loading="loading"
          :error="listError"
          :can-create="rights.edit && !!createFrom"
          :busy="busy"
          :actions-of="actionsOf"
          @choose="chooseRow"
          @pick-menu="openMenu"
          @create="(button: HTMLElement) => show({ kind: 'create', from: createFrom }, button)"
        />
        <div v-bind="splitter('left')" class="station-splitter is-left" @pointerdown="resize('left', $event)" @keydown="resizeByKey('left', $event)" />
        <GitStationGraph
          ref="graph"
          :key="projectId ?? ''"
          class="station-center"
          :history="history"
          :pick="pick"
          :merges="merges"
          :ends="popup?.view.kind === 'merge' ? ends : null"
          :refreshing="refreshing"
          :loading-more="reads === 'more'"
          :error="historyError"
          :actions-of="actionsOf"
          :fresh="fresh"
          @refresh="refresh"
          @more="readMore"
          @retry="read(failedCursor)"
          @need="(sha: string) => seek(() => sha)"
          @pick="(next: StationPick) => { pick = next }"
          @pick-act="act"
          @pick-menu="openMenu"
          @copied="sayCopied"
        >
          <template #start>
            <button type="button" class="station-side" :aria-expanded="side === 'left'" :title="word('branches')" :aria-label="word('branches')" data-test="station-left" @click="toggleSide('left')"><GitIcon name="git" /></button>
          </template>
          <template #sync>
            <span v-if="baseName && remote !== false" ref="baseRoom" class="station-base" :title="baseName" data-test="station-base">
              <span ref="baseWhole" class="station-base-box is-whole" aria-hidden="true"><GitIcon name="star" :size="13" /><span class="station-base-text" :data-text="baseName" /></span>
              <span class="station-base-box"><GitIcon name="star" :size="13" /><span class="station-base-text">{{ baseCut ? baseName.slice(baseName.lastIndexOf('/') + 1) : baseName }}</span></span>
            </span>
            <button v-for="{ op, title, count, blocked } in sync" :key="op" type="button" class="station-act" :class="{ 'is-go': count && !blocked }" :disabled="busy || blocked" :title="title" :data-test="`station-${op}`" @click="actOnBase(op, $event.currentTarget as HTMLElement)"><GitIcon :name="OP_ICONS[op]" />{{ word(op) }}<b v-if="count">{{ count }}</b></button>
            <span v-if="remote === false" class="station-none" data-test="station-no-remote"><GitIcon name="cloud" />{{ word('no_remote') }}</span>
          </template>
          <template v-if="stopped.length" #band>
            <div v-for="merge in stopped" :key="merge.mergeId" class="station-band" role="status" data-test="station-band">
              <GitIcon name="conflict" /><b>{{ merge.conflicts ? t('gui.git.station.conflicts', { n: merge.conflicts }) : word('conflicts_unknown') }}</b>
              <span :title="`${merge.source} → ${merge.target}`">{{ merge.source }} → {{ merge.target }}</span>
              <button v-if="rights.merge" type="button" class="station-act" :disabled="busy" data-test="station-abort" @click="show({ kind: 'abort', merge }, $event.currentTarget as HTMLElement)"><GitIcon name="x" />{{ word('abort') }}</button>
            </div>
          </template>
          <template #end>
            <button type="button" class="station-side" :aria-expanded="side === 'right'" :title="word('picked')" :aria-label="word('picked')" data-test="station-right" @click="toggleSide('right')"><GitIcon name="detail" /></button>
          </template>
        </GitStationGraph>
        <div v-bind="splitter('right')" class="station-splitter is-right" @pointerdown="resize('right', $event)" @keydown="resizeByKey('right', $event)" />
        <GitStationDetail class="station-right" :pick="pick" :history="history" :branches="branches" :merges="merges" :actions-of="actionsOf" :busy="busy" @pick="reveal" @pick-act="act" @pick-menu="openMenu" @copied="sayCopied" />
      </div>
      <GitStationActions
        v-if="popup"
        :key="popup.id"
        :view="popup.view"
        :place="popup.place"
        :sheet="phone"
        :actions="popup.view.kind === 'menu' ? actionsOf(popup.view.pick) : []"
        :branches="branches"
        :merges="merges"
        :history="history"
        :remote="remote === true"
        :busy="busy"
        :error="refusal"
        @act="act"
        @copied="onCopied"
        @run="run($event, popup.place, popup.id)"
        @ends="ends = $event"
        @close="closePopup"
      />
      <ToastHost :toasts="toasts" :dismiss-label="word('close')" @dismiss="toasts = []" />
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCapabilities } from '@shared/permissions/capabilities'
import IconButton from '../../components/ui/IconButton.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import ToastHost, { type ToastHostItem } from '../../components/ui/ToastHost.vue'
import GitIcon from './GitIcon.vue'
import GitStationActions from './GitStationActions.vue'
import GitStationBranches from './GitStationBranches.vue'
import GitStationDetail from './GitStationDetail.vue'
import GitStationGraph from './GitStationGraph.vue'
import GitStationPhone from './GitStationPhone.vue'
import { abortStationMerge, createStationBranch, deleteStationBranch, fetchGitConfig, fetchStationBase, fetchStationBranches, fetchStationHistory, gitErrorOf, importStationBranch, mergeStationBranches, pushBranch } from './api'
import { baseOf, blockedText, commitsSince, followPointer, hasRemote, isStopped, OP_ICONS, pickActions, syncActions, zoomOf, type BranchOp, type BranchRow, type MenuPlace, type MergeEnds, type PickAction, type PopupPlace, type RemoteSetting, type StationOp, type StationPopup, type StationRequest, type StationRights } from './stationBranches'
import { pickedSha, type StationPick } from './stationGraph'
import { joinHistory, type StationBase, type StationBranch, type StationFlow, type StationHistory, type StationMerge } from './stationWire'
const props = defineProps<{ open: boolean; projectId: string | null; readOnly: boolean }>()
const emit = defineEmits<{ close: []; changed: [] }>()
const { t, te } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

// ── The window's place and size ──
// The shell reads the first size once, when it is made; a window that no longer fits is fitted again as it opens.
const fitted = (width: number, height: number) => {
  const w = Math.min(width, Math.max(0, window.innerWidth - 40))
  const h = Math.min(height, Math.max(0, window.innerHeight - 80))
  return { x: Math.round((window.innerWidth - w) / 2), y: Math.max(0, Math.round((window.innerHeight - h) / 3)), width: w, height: h }
}
const place = fitted(1100, 700)
const filled = ref(false)
const minimized = ref(false)
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
function fitOnOpen(): void {
  const now = shell.value?.geometry?.()
  if (now && (now.width > window.innerWidth || now.height > window.innerHeight)) shell.value?.setGeometry(fitted(now.width, now.height))
}
/** Keep the whole window on a screen that has become smaller. */
function keepInside(): void {
  const now = shell.value?.geometry?.()
  if (!now || !props.open || filled.value) return
  const width = Math.min(now.width, window.innerWidth)
  const height = Math.min(now.height, window.innerHeight)
  const x = Math.max(0, Math.min(now.x, window.innerWidth - width))
  const y = Math.max(0, Math.min(now.y, window.innerHeight - height))
  if (x !== now.x || y !== now.y || width !== now.width || height !== now.height) shell.value?.setGeometry({ x, y, width, height })
}
watch(filled, keepInside)
window.addEventListener('resize', keepInside)
function restore(): void { minimized.value = false; shell.value?.bringToFront() }
defineExpose({ restore })

// ── The layout: a station as narrow as a phone shows one page at a time and has no graph ──
const PHONE_MOST = 560
const station = ref<HTMLElement | null>(null)
/** The width of the station; while it is hidden, the last one it had. */
const width = ref(window.innerWidth)
const phone = computed(() => width.value <= PHONE_MOST)
const pages = ref<InstanceType<typeof GitStationPhone> | null>(null)
watch(phone, () => {
  popup.value = null; side.value = undefined
  const { value: chosen } = pick
  if (!phone.value && chosen) void nextTick(() => reveal(chosen))
})
/** The column shown over the graph while the window is too narrow for three. */
const side = ref<'left' | 'right' | undefined>()
function toggleSide(to: 'left' | 'right'): void { side.value = side.value === to ? undefined : to }

// ── The widths of the side columns, kept in this browser ──
interface Widths { left: number; right: number }
const WIDTHS_KEY = 'fg.git.station.widths'
const FIRST: Widths = { left: 264, right: 296 }
const LEAST: Widths = { left: 200, right: 240 }
const CENTER_LEAST = 360
const STEP = 16
function readWidths(): Widths {
  try {
    const { left, right } = JSON.parse(localStorage.getItem(WIDTHS_KEY) ?? '') as Widths
    if (Number.isFinite(left) && Number.isFinite(right)) return { left: Math.max(LEAST.left, left), right: Math.max(LEAST.right, right) }
  } catch { /* Nothing kept, or storage is off. */ }
  return FIRST
}
const kept = ref(readWidths())
const columns = ref<HTMLElement | null>(null)
/** The width of the three columns; 0 until it is measured. */
const room = ref(0)
/** The kept widths, cut only as far as the graph needs it; more room brings them back. */
const shown = computed((): Widths => {
  const { left, right } = kept.value
  const over = room.value ? left + right + CENTER_LEAST - room.value : 0
  const slack = left - LEAST.left + right - LEAST.right
  if (over <= 0 || !slack) return kept.value
  const part = Math.min(over, slack) / slack
  return { left: Math.floor(left - (left - LEAST.left) * part), right: Math.floor(right - (right - LEAST.right) * part) }
})
const mostOf = (of: keyof Widths): number => (room.value ? Math.max(LEAST[of], room.value - CENTER_LEAST - shown.value[of === 'left' ? 'right' : 'left']) : Infinity)
function setWidth(of: keyof Widths, width: number): void {
  kept.value = { ...shown.value, [of]: Math.round(Math.max(LEAST[of], Math.min(width, mostOf(of)))) }
}
function keepWidths(): void {
  try { localStorage.setItem(WIDTHS_KEY, JSON.stringify(kept.value)) } catch { /* Storage is off: the widths last as long as the window. */ }
}
const splitter = (of: keyof Widths) => ({
  role: 'separator', tabindex: 0, title: word(`resize_${of}`), 'aria-label': word(`resize_${of}`), 'aria-orientation': 'vertical' as const, 'data-test': `station-resize-${of}`,
  'aria-valuenow': shown.value[of], 'aria-valuemin': LEAST[of], 'aria-valuemax': room.value ? mostOf(of) : undefined,
})
let stopResize: (() => void) | null = null
function resize(of: keyof Widths, event: PointerEvent): void {
  if (event.button || !columns.value) return
  event.preventDefault()
  ;(event.currentTarget as HTMLElement).focus({ preventScroll: true })
  const from = shown.value[of]
  stopResize?.()
  stopResize = followPointer(event, zoomOf(columns.value), (x) => setWidth(of, from + (of === 'left' ? x : -x)), keepWidths)
}
function resizeByKey(of: keyof Widths, event: KeyboardEvent): void {
  const wider = of === 'left' ? 'ArrowRight' : 'ArrowLeft'
  if (event.key === 'Home') setWidth(of, LEAST[of])
  else if (event.key === 'End' && room.value) setWidth(of, mostOf(of))
  else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') setWidth(of, shown.value[of] + (event.key === wider ? STEP : -STEP))
  else return
  event.preventDefault()
  keepWidths()
}
function measure(): void {
  room.value = columns.value?.clientWidth ?? 0
  width.value = station.value?.clientWidth || width.value
}
const resized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
watch([station, columns], (elements) => {
  resized?.disconnect()
  for (const element of elements) if (element) resized?.observe(element)
  measure()
}, { flush: 'post' })

// ── What was done ──
const TOAST_MS = 2600
/** One at a time: the next one takes its place. */
const toasts = ref<ToastHostItem[]>([])
let said = 0
function say(message: string): void { toasts.value = [{ id: ++said, message, tone: 'info', duration: TOAST_MS }] }
const done = (key: string, values: Record<string, unknown> = {}): string => t(`gui.git.station.done.${key}`, values)
const FRESH_MS = 2000
/** The commit an action has just made or brought, for a moment. */
const fresh = ref<string | null>(null)
let freshTimer: ReturnType<typeof setTimeout> | undefined
function setFresh(sha: string | null): void {
  clearTimeout(freshTimer)
  fresh.value = sha
  if (sha) freshTimer = setTimeout(() => { fresh.value = null }, FRESH_MS)
}

// ── Branches ──
const branches = shallowRef<StationBranch[]>([])
const merges = shallowRef<StationMerge[]>([])
const loading = ref(false)
const listError = ref('')
const configured = ref<RemoteSetting>('unread')
let generation = 0
let disposed = false
const current = (at: number, project: string) => !disposed && props.open && generation === at && props.projectId === project
function failure(error: unknown) { return word(gitErrorOf(error).status === 403 ? 'denied' : 'failed') }
const branchAt = (name: string, remote: boolean): StationBranch | null => branches.value.find(row => row.name === name && (row.kind === 'remote_only') === remote) ?? null
async function readConfig(project: string, at: number): Promise<void> {
  try {
    const { enabled, repoUrl } = await fetchGitConfig(project)
    if (current(at, project)) configured.value = enabled && !!repoUrl.trim()
  } catch {
    // An answer read before still holds.
    if (current(at, project) && typeof configured.value !== 'boolean') configured.value = 'failed'
  }
}
/** Read the branches, the first page of the history and the settings; what is shown stays until the answer is there. True once the branches and the history are both new. */
async function load(): Promise<boolean> {
  const project = props.projectId
  if (!props.open || !project) return false
  const at = ++generation
  loading.value = true; listError.value = ''; restarts = 0
  const page = read(null)
  void readConfig(project, at)
  try {
    const catalog = await fetchStationBranches(project)
    if (!current(at, project)) return false
    branches.value = catalog.branches
    merges.value = catalog.merges
    const { value: chosen } = pick
    // A remote branch that has been imported goes on as the local one.
    if (chosen?.kind === 'branch' && chosen.remote && !branchAt(chosen.name, true) && branchAt(chosen.name, false)) pick.value = { ...chosen, remote: false }
    else if (!chosen || (chosen.kind === 'branch' && !branchAt(chosen.name, chosen.remote))) {
      pages.value?.leave()
      const base = baseOf(catalog.branches)
      pick.value = base && { kind: 'branch', name: base.name, remote: false }
    }
  } catch (error) {
    if (current(at, project)) listError.value = failure(error)
    return false
  } finally { if (current(at, project)) loading.value = false }
  return await page && current(at, project)
}
async function refresh(): Promise<void> {
  if (await load()) say(done('refreshed'))
}

// ── What may be done ──
const capabilities = useCapabilities(() => props.projectId)
const rights = computed((): StationRights => ({
  edit: capabilities.refusal('project.settings.edit') === null,
  merge: capabilities.refusal('project.git.merge') === null,
  fetch: !props.readOnly && capabilities.refusal('project.git.write') === null,
}))
/** The projects an action of this window is running in. */
const running = ref(new Set<string>())
const busy = computed(() => !!props.projectId && running.value.has(props.projectId))
/** The project has an origin; null while that is not known. */
const remote = computed(() => (hasRemote(configured.value, branches.value, history.value) ? true : configured.value === false ? false : null))
/** Fetch and push on the bar, each with what is waiting for it. */
const sync = computed(() => syncActions(history.value?.base ?? null, remote.value === true, rights.value).map(({ op, blocked, count }) => ({
  op,
  blocked: blocked !== null,
  // Nothing to push is seen by itself; what keeps a push back is said.
  title: blocked && blocked !== 'no_commits' ? blockedText({ blocked, count }, t, te) : word(op),
  count: (op === 'fetch' ? history.value?.base.behind : history.value?.base.ahead) ?? 0,
})))
const stopped = computed(() => merges.value.filter(isStopped))
const actionsOf = computed(() => (picked: StationPick): PickAction[] => pickActions(picked, { branches: branches.value, merges: merges.value, history: history.value, remote: remote.value, rights: rights.value }))
/** Where a new branch of the list starts at first: the base. */
const createFrom = computed(() => (branches.value.find(row => row.kind === 'base' && row.canBeSource) ?? branches.value.find(row => row.canBeSource))?.name ?? '')

// ── The small window beside the pressed button ──
const popup = shallowRef<{ id: number; view: StationPopup; place: PopupPlace } | null>(null)
const refusal = ref('')
const ends = shallowRef<MergeEnds | null>(null)
let popups = 0
/** The button the small window belongs to; null for one opened at the pointer. */
let trigger: HTMLElement | null = null
function placeOf(at: MenuPlace): PopupPlace {
  const area = station.value?.getBoundingClientRect()
  if (!station.value || !area) return { left: 0, top: 0, bottom: 0 }
  // The whole app may be drawn larger; the place is in the station's own px.
  const zoom = zoomOf(station.value)
  const { left, top, bottom } = at instanceof HTMLElement ? at.getBoundingClientRect() : { left: at.x, top: at.y, bottom: at.y }
  return { left: (left - area.left) / zoom, top: (top - area.top) / zoom, bottom: (bottom - area.top) / zoom }
}
function showAt(view: StationPopup, place: PopupPlace, error = ''): void {
  refusal.value = error; ends.value = null
  popup.value = { id: ++popups, view, place }
}
function show(view: StationPopup, at: MenuPlace): void {
  trigger = at instanceof HTMLElement ? at : null
  showAt(view, placeOf(at))
}
/** The focus goes back to the button, unless the person has moved it elsewhere meanwhile. */
function closePopup(): void {
  const focused = document.activeElement
  const mine = !focused || focused === document.body || !!focused.closest('[data-test=station-popup]')
  popup.value = null
  void nextTick(() => {
    if (popup.value || !mine) return
    const to = trigger?.isConnected ? trigger : station.value
    to?.focus({ preventScroll: true })
  })
}
/** A click beside the menu closes it; a click on a button then does its own work. The other small windows stay. */
function onClick(event: MouseEvent): void {
  if (popup.value?.view.kind === 'menu' && !(event.target as Element).closest('[data-test=station-popup]')) popup.value = null
}
/** Escape closes the small window alone; the station takes the next one. */
function onEscape(event: KeyboardEvent): void {
  if (!popup.value || event.isComposing) return
  event.preventDefault()
  event.stopPropagation()
  closePopup()
}
function openMenu(picked: StationPick, at: MenuPlace): void {
  if (!busy.value && actionsOf.value(picked).length) show({ kind: 'menu', pick: picked }, at)
}
/** The small window stays: only a copy from the menu itself closes it. */
function sayCopied(sha: string): void { say(done('copied', { sha })) }
function onCopied(sha: string): void {
  closePopup()
  sayCopied(sha)
}

// ── Actions ──
/** An action of a pick, pressed on its own button or in the menu: ask first, or run at once. */
function act(op: StationOp, picked: StationPick, button?: HTMLElement): void {
  const place = button ? placeOf(button) : popup.value?.place
  const action = actionsOf.value(picked).find(item => item.op === op)
  if (!place || !action || action.blocked) return
  if (op === 'open_flow') {
    const groupId = picked.kind === 'flow' ? picked.groupId : history.value?.commits.find(commit => commit.sha === pickedSha(history.value!, picked))?.groupId
    const flow = history.value?.flows.find(item => item.groupId === groupId)
    popup.value = null
    if (flow) openFlow(flow)
    return
  }
  const branch = picked.kind === 'branch' ? branchAt(picked.name, picked.remote) : null
  if (!branch || busy.value) return
  if (button) trigger = button
  if (op === 'push') showAt({ kind: 'push' }, place)
  else if (op === 'fetch') { popup.value = null; void run({ op }, place) }
  else if (op === 'create') showAt({ kind: 'create', from: branch.name }, place)
  else if (op === 'delete') showAt({ kind: 'delete', branch }, place)
  else if (op === 'merge') showAt({ kind: 'merge', source: branch.kind === 'base' ? '' : branch.name, target: baseOf(branches.value)?.name ?? '' }, place)
  else if (op === 'import') { popup.value = null; void run({ op, name: branch.name }, place) }
}
function actOnBase(op: BranchOp, button: HTMLElement): void {
  if (op === 'push') show({ kind: 'push' }, button)
  else if (op === 'fetch') { trigger = button; void run({ op }, placeOf(button)) }
}
/** Send it. `done` is false when it stopped half way; `view` is what the small window has to show for it, `said` what is said of it. */
async function send(project: string, request: StationRequest): Promise<{ done: boolean; view?: StationPopup; said?: string }> {
  if (request.op === 'create') await createStationBranch(project, request.name, request.source)
  else if (request.op === 'import') await importStationBranch(project, request.name)
  else if (request.op === 'delete') await deleteStationBranch(project, request.name)
  else if (request.op === 'abort') await abortStationMerge(project, request.merge.mergeId)
  else if (request.op === 'push') await pushBranch(project, null)
  else if (request.op === 'fetch') {
    const { advanced, ahead, behind } = await fetchStationBase(project)
    if (!advanced && behind) return { done: false, view: { kind: 'behind', ahead, behind } }
  } else {
    const merge = await mergeStationBranches(project, request.source, request.target, request.push)
    if (merge && props.projectId === project) merges.value = [...merges.value.filter(item => item.mergeId !== merge.mergeId), merge]
    if (merge && isStopped(merge)) return { done: false, said: merge.conflicts ? done('conflicts', { n: merge.conflicts }) : word('state.conflict') }
    return { done: !merge }
  }
  return { done: true }
}
/** Say what was done. What a fetch brought is only known once the history is read again. */
function sayDone(request: StationRequest, ahead: number | null): void {
  if (request.op === 'merge') say(done(request.push ? 'merged_pushed' : 'merged', { source: request.source, target: request.target }))
  else if (request.op === 'push') { if (ahead) say(done('pushed', { n: ahead })) }
  else if (request.op === 'create') say(done('created', { name: request.name }))
  else if (request.op === 'delete') say(done('deleted', { name: request.name }))
  else if (request.op === 'import') say(done('imported', { name: request.name }))
  else if (request.op === 'abort') say(done('aborted'))
}
/** On the history read after it: mark the new commit, and pick what the action was about unless another pick came in between. */
function showResult(request: StationRequest, before: StationBase | null, free: boolean): void {
  const now = history.value
  if (!now) return
  const tipOf = (name: string): string | null => now.refs.find(ref => ref.kind !== 'remote' && ref.name === name)?.tip ?? null
  if (request.op === 'merge') {
    const tip = tipOf(request.target)
    setFresh(tip)
    if (free) void reveal(tip && request.target === now.base.branch ? { kind: 'commit', sha: tip } : { kind: 'branch', name: request.target, remote: false })
  } else if (request.op === 'create' || request.op === 'import') {
    if (request.op === 'create') setFresh(tipOf(request.name))
    if (free) void reveal({ kind: 'branch', name: request.name, remote: false })
  } else if (request.op === 'fetch' && before && now.base.tip !== before.tip) {
    const count = commitsSince(now, now.base.tip, before.tip)
    setFresh(now.base.tip)
    if (free) void reveal({ kind: 'branch', name: now.base.branch, remote: false })
    if (count) say(done('fetched', { n: count }))
  }
}
/** Codes the server has more than one name for. */
const SAME_TEXT: Readonly<Record<string, string>> = {
  push_rejected: 'merge_push_rejected', branch_merge_push_failed: 'merge_push_rejected', merge_target_busy: 'branch_in_use',
  branch_merge_source_not_found: 'branch_not_found', branch_merge_target_not_found: 'branch_not_found', branch_source_not_found: 'branch_not_found',
}
function refusalText(error: unknown): string {
  const { code, status, network, details } = gitErrorOf(error)
  if (network) return t('gui.git.notice.network')
  // The server took the work and runs it after the one that holds the repository.
  if (details.queued === true) return t('gui.git.worktree.notice.queued')
  const name = code ? SAME_TEXT[code] ?? code : ''
  const key = ['station.error', 'station.blocked', 'notice', 'worktree.notice'].map(section => `gui.git.${section}.${name}`).find(item => name && te(item))
  return key ? t(key) : word(status === 403 ? 'denied' : 'failed')
}
let visit = 0
/** `asked` is the small window that sent it: it closes when the work is done and shows a refusal. */
async function run(request: StationRequest, place: PopupPlace, asked?: number): Promise<void> {
  const project = props.projectId
  if (!props.open || !project || busy.value) return
  const at = visit
  const here = (): boolean => !disposed && props.open && visit === at
  const before = history.value?.base ?? null
  let picked = pick.value
  let finished = false
  running.value.add(project); refusal.value = ''
  try {
    const result = await send(project, request)
    finished = result.done
    if (here()) {
      if (result.view) showAt(result.view, place)
      else if (asked && popup.value?.id === asked) closePopup()
      if (request.op === 'create' || request.op === 'import') {
        // Its row is there once the lists are read again. A pick made meanwhile stays.
        if (pick.value === picked) {
          choose({ kind: 'branch', name: request.name, remote: false })
          picked = pick.value
        }
      } else if (request.op === 'delete' && pick.value?.kind === 'branch' && pick.value.name === request.name) pages.value?.leave()
      if (finished) sayDone(request, before?.ahead ?? null)
      else if (result.said) say(result.said)
    }
  } catch (error) {
    if (here()) {
      if (asked && popup.value?.id === asked) refusal.value = refusalText(error)
      else showAt({ kind: 'refused', op: request.op }, place, refusalText(error))
    }
  } finally {
    running.value.delete(project)
    if (!disposed && props.projectId === project) {
      void load().then((read) => { if (read && finished && here()) showResult(request, before, pick.value === picked) })
      emit('changed')
    }
  }
}

// ── History ──
const history = shallowRef<StationHistory | null>(null)
/** Which page is being read. */
const reads = ref<'' | 'first' | 'more'>('')
const historyError = ref('')
const failedCursor = ref<string | null>(null)
const refreshing = computed(() => loading.value || busy.value || reads.value === 'first')
let reading: Promise<boolean> | null = null
/** Times in a row the list started over because a branch moved; past the limit it is an error. */
let restarts = 0
const MAX_RESTARTS = 3
/** Read the first page (null) or the next one; true once it is shown. */
function read(cursor: string | null): Promise<boolean> {
  const project = props.projectId
  if (!props.open || !project) return Promise.resolve(false)
  const page = readPage(project, generation, cursor).finally(() => { if (reading === page) reading = null })
  reading = page
  return page
}
async function readPage(project: string, at: number, cursor: string | null): Promise<boolean> {
  reads.value = cursor ? 'more' : 'first'; historyError.value = ''
  let moved = false
  try {
    const page = await fetchStationHistory(project, cursor)
    if (!current(at, project)) return false
    history.value = cursor && history.value ? joinHistory(history.value, page) : page
    if (cursor) restarts = 0
    return true
  } catch (error) {
    if (!current(at, project)) return false
    // A branch moved between two pages: the list starts over.
    const expired = cursor !== null && gitErrorOf(error).code === 'history_moved'
    moved = expired && ++restarts <= MAX_RESTARTS
    if (!moved) {
      historyError.value = failure(error)
      // An expired cursor never works again: the next try goes from the first page, with a new count.
      failedCursor.value = expired ? null : cursor
      if (expired) restarts = 0
    }
  } finally { if (current(at, project)) reads.value = '' }
  return moved ? readPage(project, at, null) : false
}
function readMore(): void {
  if (!reads.value && history.value?.nextCursor) void read(history.value.nextCursor)
}
let seeking = 0
/** Read on until the commit `find` names is there; null when it is nowhere in the history. */
async function seek(find: () => string | null): Promise<string | null> {
  const mine = ++seeking
  const at = generation
  for (;;) {
    if (reading) await reading
    if (mine !== seeking || at !== generation || !history.value) return null
    const sha = find()
    if (!sha || history.value.commits.some(commit => commit.sha === sha)) return sha
    if (reading) continue
    if (!history.value.nextCursor || !(await read(history.value.nextCursor))) return null
  }
}

// ── The base's name on the bar ──
/** The base's name on the bar: without its folders where the whole name has no room. */
const baseName = computed(() => history.value?.base.branch ?? '')
/** What the bar leaves for the name, and an unseen box with the whole name: neither changes with what is shown. */
const baseRoom = ref<HTMLElement | null>(null)
const baseWhole = ref<HTMLElement | null>(null)
const baseCut = ref(false)
function measureBase(): void {
  if (baseRoom.value && baseWhole.value) baseCut.value = baseWhole.value.getBoundingClientRect().width > baseRoom.value.getBoundingClientRect().width + 0.1
}
const baseResized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measureBase)
watch([baseRoom, baseWhole, baseName], () => {
  baseResized?.disconnect()
  for (const element of [baseRoom.value, baseWhole.value]) if (element) baseResized?.observe(element)
  measureBase()
}, { flush: 'post' })

// ── What is picked ──
const pick = shallowRef<StationPick | null>(null)
const graph = ref<InstanceType<typeof GitStationGraph> | null>(null)
const chooseRow = ({ name, branch, flow }: BranchRow): Promise<void> => reveal(flow ? { kind: 'flow', groupId: flow.groupId } : { kind: 'branch', name, remote: branch?.kind === 'remote_only' })
/** Pick it. On a phone this opens its page. */
function choose(chosen: StationPick): void {
  pages.value?.enter(chosen)
  pick.value = chosen
}
/** A phone went one page back. The pick is a new object, so an action that ends later opens no page over this one. */
function goBack(to: StationPick | null = pick.value): void { pick.value = to && { ...to } }
/** Pick it and bring its row into view, reading on until it is there. */
async function reveal(chosen: StationPick): Promise<void> {
  choose(chosen)
  const sha = await seek(() => (history.value ? pickedSha(history.value, chosen) : null))
  if (sha && pick.value === chosen) await graph.value?.goTo(sha)
}
/** Show the Flow in the Designer; the window steps aside to the title bar, or it would cover it. */
function openFlow(flow: StationFlow): void {
  window.dispatchEvent(new CustomEvent('fg:open_flow', { detail: { flowId: flow.groupId, flowName: flow.title || flow.groupId } }))
  minimized.value = true
}

watch(() => [props.open, props.projectId], () => {
  generation++; visit++; branches.value = []; merges.value = []; configured.value = 'unread'; listError.value = ''; loading.value = false; minimized.value = false
  filled.value = false; side.value = undefined; pick.value = null; popup.value = null; refusal.value = ''; trigger = null
  history.value = null; reads.value = ''; historyError.value = ''; reading = null; toasts.value = []; setFresh(null)
  if (props.open) { fitOnOpen(); keepInside(); void load() }
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; generation++; window.removeEventListener('resize', keepInside); setFresh(null); stopResize?.(); resized?.disconnect(); baseResized?.disconnect() })
</script>

<style scoped>
.station { position:relative; height:100%; outline:none; container-type:inline-size; color:var(--fg2-text); font-family:var(--fg2-font); font-size:var(--fg2-fs-sub) }
.station-columns { position:relative; display:grid; grid-template:minmax(0, 1fr) / var(--station-left) minmax(360px, 1fr) var(--station-right); height:100%; border:1px solid var(--fg2-line); border-radius:var(--fg2-control-radius); overflow:auto hidden }
.station-left { grid-area:1 / 1; border-right:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
.station-center { grid-area:1 / 2 }
.station-right { grid-area:1 / 3; border-left:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
/* A drag handle over the line between two columns. */
.station-splitter { z-index:2; width:var(--fg2-splitter-size); cursor:col-resize; touch-action:none }
.station-splitter.is-left { grid-area:1 / 1; justify-self:end; transform:translateX(50%) }
.station-splitter.is-right { grid-area:1 / 3; justify-self:start; transform:translateX(-50%) }
.station-splitter:hover { background:var(--fg2-splitter-hover-bg) }
.station-splitter:active { background:var(--fg2-splitter-active-bg) }
.station-splitter:focus-visible { outline:2px solid var(--fg2-focus); outline-offset:-2px }
.station-side { background:var(--fg2-control-surface-flat); color:var(--fg2-control-fg); border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); font:inherit }
.station-act { display:inline-flex; flex:none; align-items:center; gap:5px; height:30px; padding:0 8px 0 6px; border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); background:none; color:var(--fg2-text-2); font:inherit; font-weight:650; white-space:nowrap; cursor:pointer }
.station-act b { box-sizing:border-box; min-width:18px; padding:1px 5px; border-radius:9px; background:color-mix(in srgb, var(--fg2-bg) 40%, transparent); text-align:center }
.station-act.is-go { border-color:var(--fg2-blue); background:color-mix(in srgb, var(--fg2-blue) 72%, var(--fg2-bg)); color:var(--fg2-text) }
.station-act:disabled { opacity:var(--fg2-control-disabled-opacity-strong); cursor:default }
.station-act:focus-visible { outline:2px solid var(--fg2-focus); outline-offset:-1px }
.station-base { display:grid; flex:1 0 76px; grid-template-columns:minmax(0, 1fr); justify-items:end; width:76px; min-width:76px; max-width:max-content; height:28px; overflow:hidden }
.station-base-box { box-sizing:border-box; display:flex; grid-area:1 / 1; align-items:center; gap:5px; min-width:76px; max-width:100%; height:28px; padding:0 8px; border:1px solid var(--fg2-status-info-border); border-radius:var(--fg2-control-radius-sm); background:var(--fg2-status-info-bg); color:var(--fg2-status-info-fg); font-weight:650; white-space:nowrap }
.station-base-box > :first-child { flex:none }
.station-base-box.is-whole { justify-self:start; width:max-content; max-width:none; visibility:hidden }
.station-base-text { min-width:0; overflow:hidden; text-overflow:ellipsis }
.is-whole .station-base-text::before { content:attr(data-text) }
.station-none { display:inline-flex; flex:none; align-items:center; gap:5px; color:var(--fg2-muted); white-space:nowrap }
.station-band { box-sizing:border-box; display:flex; flex:none; align-items:center; gap:10px; height:44px; padding:0 14px; border-bottom:1px solid var(--fg2-status-danger-border); background:var(--fg2-status-danger-bg); color:var(--fg2-status-danger-fg) }
.station-band b { flex:none; white-space:nowrap }
.station-band > span { flex:1; min-width:0; overflow:hidden; color:var(--fg2-text-2); font-family:ui-monospace, Consolas, 'Liberation Mono', monospace; text-overflow:ellipsis; white-space:nowrap }
.station-side { display:none; flex:none; place-items:center; width:30px; height:30px; padding:0; cursor:pointer }.station-side[aria-expanded=true] { color:var(--fg2-status-info-fg); border-color:var(--fg2-status-info-border) }
/* Too narrow for three columns (200 + 360 + 240 and the border): the graph stays, the other two open over it below its bar. */
@container (width < 802px) {
  .station-base { display:none }
  .station-band { padding:0 10px }
  .station-columns { grid-template-columns:minmax(0, 1fr) }
  .station-center { grid-area:1 / 1 }
  .station-splitter { display:none }
  .station-side { display:inline-grid }
  .station-columns .station-left,.station-columns .station-right { display:none; position:absolute; top:50px; bottom:0; z-index:1; grid-area:auto; width:min(290px, 88%); box-sizing:border-box; background:var(--fg2-panel) }
  .station-left { left:0 }.station-right { right:0 }
  .station-columns[data-side=left] .station-left,.station-columns[data-side=right] .station-right { display:flex }
}
/* A phone's screen has no edge to spare. */
@media (max-width: 600px) {
  :global(.ui-modeless-panel:has(.station) .ui-modeless-body) { padding:0 }
  .station-columns { border:0; border-radius:0 }
}
/* A phone's window already takes the whole screen. */
html[data-device^='phone'] .station-fill { display:none }
/* 32px buttons with a centred 44px area. */
html[data-device]:not([data-device='desktop']) .station-side,
html[data-device]:not([data-device='desktop']) .station-act { position:relative; min-width:32px; min-height:32px }
html[data-device]:not([data-device='desktop']) .station-side::after,
html[data-device]:not([data-device='desktop']) .station-act::after { content:''; position:absolute; top:50%; left:50%; width:max(100%, 44px); height:max(100%, 44px); transform:translate(-50%, -50%) }
</style>
