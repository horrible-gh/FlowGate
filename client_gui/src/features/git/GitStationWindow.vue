<template>
  <ModelessShell ref="shell" :open="open" :close-on-escape="!popup" :minimized="minimized" :fill-screen="filled" :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="360" :min-height="280" kind-color="#52b788" @update:minimized="minimized = $event" @close="emit('close')">
    <template #header>{{ word('title') }}</template>
    <template #actions>
      <IconButton v-if="!minimized" class="station-fill" :label="word(filled ? 'unfill' : 'fill')" :title="word(filled ? 'unfill' : 'fill')" size="sm" data-modeless-action="fill" data-test="station-fill" @mousedown.stop @click="filled = !filled"><GitIcon :name="filled ? 'shrink' : 'grow'" /></IconButton>
    </template>
    <section ref="station" class="station" data-test="git-station" @click.capture="onClick" @keydown.esc="onEscape">
      <div class="station-columns" :class="{ 'has-sync': sync.length }" :data-side="side">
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
          :has-menu="hasMenu"
          @choose="chooseRow"
          @menu="(row, button) => row.branch && show({ kind: 'menu', branch: row.branch }, button)"
          @create="(button) => show({ kind: 'create', from: createFrom }, button)"
        />
        <GitStationGraph
          ref="graph"
          :key="projectId ?? ''"
          :history="history"
          :pick="pick"
          :merges="merges"
          :ends="popup?.view.kind === 'merge' ? ends : null"
          :refreshing="loading || busy || reads === 'first'"
          :loading-more="reads === 'more'"
          :error="historyError"
          @refresh="load"
          @more="readMore"
          @retry="read(failedCursor)"
          @need="(sha) => seek(() => sha)"
          @pick="(next) => { pick = next }"
          @menu="openLabelMenu"
        >
          <template #start>
            <button type="button" class="station-side" :aria-expanded="side === 'left'" :title="word('branches')" :aria-label="word('branches')" data-test="station-left" @click="toggleSide('left')"><GitIcon name="git" /></button>
          </template>
          <template v-if="sync.length" #sync>
            <button v-for="{ op, blocked } in sync" :key="op" type="button" class="station-act" :disabled="busy || blocked !== null" :title="blocked ? t(blockedKey(blocked, te)) : undefined" :data-test="`station-${op}`" @click="actOnBase(op, $event.currentTarget as HTMLElement)"><GitIcon :name="OP_ICONS[op]" />{{ word(op) }}</button>
          </template>
          <template v-if="stopped.length" #band>
            <div v-for="merge in stopped" :key="merge.mergeId" class="station-band" role="status" data-test="station-band">
              <GitIcon name="conflict" /><b :title="`${merge.source} → ${merge.target}`">{{ merge.source }} → {{ merge.target }}</b>
              <button v-if="rights.merge" type="button" class="station-act" :disabled="busy" data-test="station-abort" @click="show({ kind: 'abort', merge }, $event.currentTarget as HTMLElement)"><GitIcon name="x" />{{ word('abort') }}</button>
            </div>
          </template>
          <template #end>
            <button type="button" class="station-side" :aria-expanded="side === 'right'" :title="word('picked')" :aria-label="word('picked')" data-test="station-right" @click="toggleSide('right')"><GitIcon name="detail" /></button>
          </template>
        </GitStationGraph>
        <GitStationDetail class="station-right" :pick="pick" :history="history" :branches="branches" :merges="merges" :rights="rights" :busy="busy" @open-flow="openFlow" @act="act" />
      </div>
      <GitStationActions
        v-if="popup"
        :key="popup.id"
        :view="popup.view"
        :place="popup.place"
        :actions="popup.view.kind === 'menu' ? branchActions(popup.view.branch, rights) : []"
        :branches="branches"
        :merges="merges"
        :history="history"
        :remote="remote"
        :busy="busy"
        :error="refusal"
        @act="act"
        @run="run"
        @ends="ends = $event"
        @close="closePopup"
      />
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCapabilities } from '@shared/permissions/capabilities'
import IconButton from '../../components/ui/IconButton.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import GitIcon from './GitIcon.vue'
import GitStationActions from './GitStationActions.vue'
import GitStationBranches from './GitStationBranches.vue'
import GitStationDetail from './GitStationDetail.vue'
import GitStationGraph from './GitStationGraph.vue'
import { abortStationMerge, createStationBranch, deleteStationBranch, fetchGitConfig, fetchStationBase, fetchStationBranches, fetchStationHistory, gitErrorOf, importStationBranch, mergeStationBranches, pushBranch } from './api'
import { baseOf, blockedKey, branchActions, hasRemote, isStopped, OP_ICONS, syncActions, type BranchOp, type BranchRow, type MergeEnds, type PopupPlace, type RemoteSetting, type StationPopup, type StationRequest, type StationRights } from './stationBranches'
import { pickedSha, type StationPick } from './stationGraph'
import { joinHistory, type StationBranch, type StationFlow, type StationHistory, type StationMerge } from './stationWire'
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
function restore(): void { minimized.value = false; shell.value?.bringToFront() }
defineExpose({ restore })
/** The column shown over the graph while the window is too narrow for three. */
const side = ref<'left' | 'right' | undefined>()
function toggleSide(to: 'left' | 'right'): void { side.value = side.value === to ? undefined : to }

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
/** Read the branches, the first page of the history and the settings; what is shown stays until the answer is there. */
async function load() {
  const project = props.projectId
  if (!props.open || !project) return
  const at = ++generation
  loading.value = true; listError.value = ''; restarts = 0
  void read(null)
  void readConfig(project, at)
  try {
    const catalog = await fetchStationBranches(project)
    if (!current(at, project)) return
    branches.value = catalog.branches
    merges.value = catalog.merges
    const { value: chosen } = pick
    if (!chosen || (chosen.kind === 'branch' && !branchAt(chosen.name, chosen.remote))) {
      const base = baseOf(catalog.branches)
      pick.value = base && { kind: 'branch', name: base.name, remote: false }
    }
  } catch (error) { if (current(at, project)) listError.value = failure(error) }
  finally { if (current(at, project)) loading.value = false }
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
const remote = computed(() => hasRemote(configured.value, branches.value, history.value))
const sync = computed(() => syncActions(history.value?.base ?? null, remote.value, rights.value))
const stopped = computed(() => merges.value.filter(isStopped))
const hasMenu = (branch: StationBranch): boolean => branchActions(branch, rights.value).length > 0
/** Where a new branch starts at first: the picked branch, or the base. */
const createFrom = computed(() => {
  const chosen = pick.value?.kind === 'branch' ? branchAt(pick.value.name, pick.value.remote) : null
  return (chosen?.canBeSource ? chosen : branches.value.find(row => row.kind === 'base' && row.canBeSource) ?? branches.value.find(row => row.canBeSource))?.name ?? ''
})

// ── The small window beside the pressed button ──
const station = ref<HTMLElement | null>(null)
const popup = shallowRef<{ id: number; view: StationPopup; place: PopupPlace } | null>(null)
const refusal = ref('')
const ends = shallowRef<MergeEnds | null>(null)
let popups = 0
/** The button the small window belongs to. */
let trigger: HTMLElement | null = null
function placeOf(button: HTMLElement): PopupPlace {
  const area = station.value?.getBoundingClientRect()
  if (!station.value || !area) return { left: 0, top: 0, bottom: 0 }
  // The whole app may be drawn larger; the place is in the station's own px.
  const zoom = area.width / station.value.offsetWidth || 1
  const { left, top, bottom } = button.getBoundingClientRect()
  return { left: (left - area.left) / zoom, top: (top - area.top) / zoom, bottom: (bottom - area.top) / zoom }
}
function showAt(view: StationPopup, place: PopupPlace, error = ''): void {
  refusal.value = error; ends.value = null
  popup.value = { id: ++popups, view, place }
}
function show(view: StationPopup, button: HTMLElement): void {
  trigger = button
  showAt(view, placeOf(button))
}
function closePopup(): void {
  popup.value = null
  void nextTick(() => { if (!popup.value && trigger?.isConnected) trigger.focus({ preventScroll: true }) })
}
/** A click beside the small window closes it; a click on a button then does its own work. */
function onClick(event: MouseEvent): void {
  if (popup.value && !(event.target as Element).closest('[data-test=station-popup]')) popup.value = null
}
/** Escape closes the small window alone; the station takes the next one. */
function onEscape(event: KeyboardEvent): void {
  if (!popup.value || event.isComposing) return
  event.preventDefault()
  event.stopPropagation()
  closePopup()
}
function openLabelMenu(name: string, isRemote: boolean, label: HTMLElement): void {
  const branch = branchAt(name, isRemote)
  if (branch && !busy.value && hasMenu(branch)) show({ kind: 'menu', branch }, label)
}

// ── Actions ──
/** An action of a branch, pressed on its own button or in the menu: ask first, or run at once. */
function act(op: BranchOp, branch: StationBranch, button?: HTMLElement): void {
  if (button) trigger = button
  const place = button ? placeOf(button) : popup.value?.place
  if (!place || busy.value) return
  if (op === 'create') showAt({ kind: 'create', from: branch.name }, place)
  else if (op === 'delete') showAt({ kind: 'delete', branch }, place)
  else if (op === 'merge') showAt({ kind: 'merge', source: branch.kind === 'base' ? '' : branch.name, target: baseOf(branches.value)?.name ?? '' }, place)
  else if (op === 'import') { popup.value = null; void run({ op, name: branch.name }, place) }
}
function actOnBase(op: BranchOp, button: HTMLElement): void {
  if (op === 'push') show({ kind: 'push' }, button)
  else if (op === 'fetch') { trigger = button; void run({ op }, placeOf(button)) }
}
/** Send it; what comes of it that the station has to show, or null. */
async function send(project: string, request: StationRequest): Promise<StationPopup | null> {
  if (request.op === 'create') await createStationBranch(project, request.name, request.source)
  else if (request.op === 'import') await importStationBranch(project, request.name)
  else if (request.op === 'delete') await deleteStationBranch(project, request.name)
  else if (request.op === 'abort') await abortStationMerge(project, request.merge.mergeId)
  else if (request.op === 'push') await pushBranch(project, null)
  else if (request.op === 'fetch') {
    const { advanced, ahead, behind } = await fetchStationBase(project)
    if (!advanced && behind) return { kind: 'behind', ahead, behind }
  } else {
    const merge = await mergeStationBranches(project, request.source, request.target, request.push)
    if (merge && props.projectId === project) merges.value = [...merges.value.filter(item => item.mergeId !== merge.mergeId), merge]
  }
  return null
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
async function run(request: StationRequest, place = popup.value?.place): Promise<void> {
  const project = props.projectId
  if (!props.open || !project || !place || busy.value) return
  const asked = popup.value?.id
  const at = visit
  const here = (): boolean => !disposed && props.open && visit === at
  running.value.add(project); refusal.value = ''
  try {
    const result = await send(project, request)
    if (here()) {
      if (request.op === 'create' || request.op === 'import') pick.value = { kind: 'branch', name: request.name, remote: false }
      if (result) showAt(result, place)
      else if (asked && popup.value?.id === asked) closePopup()
    }
  } catch (error) {
    if (here()) {
      if (asked && popup.value?.id === asked) refusal.value = refusalText(error)
      else showAt({ kind: 'refused', op: request.op }, place, refusalText(error))
    }
  } finally {
    running.value.delete(project)
    if (!disposed && props.projectId === project) {
      void load()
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

// ── What is picked ──
const pick = shallowRef<StationPick | null>(null)
const graph = ref<InstanceType<typeof GitStationGraph> | null>(null)
async function chooseRow({ name, branch, flow }: BranchRow): Promise<void> {
  const chosen: StationPick = flow ? { kind: 'flow', groupId: flow.groupId } : { kind: 'branch', name, remote: branch?.kind === 'remote_only' }
  pick.value = chosen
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
  history.value = null; reads.value = ''; historyError.value = ''; reading = null
  if (props.open) { fitOnOpen(); void load() }
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; generation++ })
</script>

<style scoped>
.station { position:relative; height:100%; container-type:inline-size; color:var(--fg2-text); font-family:var(--fg2-font); font-size:var(--fg2-fs-sub) }
.station-columns { position:relative; display:grid; grid-template:minmax(0, 1fr) / 230px minmax(0, 1fr) 240px; height:100%; border:1px solid var(--fg2-line); border-radius:var(--fg2-control-radius); overflow:hidden }
.station-left { border-right:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
.station-right { border-left:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
.station-side { background:var(--fg2-control-surface-flat); color:var(--fg2-control-fg); border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); font:inherit }
.station-act { display:inline-flex; flex:none; align-items:center; gap:6px; height:28px; padding:0 10px 0 7px; border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); background:none; color:inherit; font:inherit; white-space:nowrap; cursor:pointer }
.station-act:disabled { opacity:var(--fg2-control-disabled-opacity-strong); cursor:default }
.station-act:focus-visible { outline:2px solid var(--fg2-focus); outline-offset:-1px }
.station-band { display:flex; flex:none; align-items:center; gap:8px; min-height:40px; padding:0 10px; border-bottom:1px solid var(--fg2-status-danger-border); background:var(--fg2-status-danger-bg); color:var(--fg2-status-danger-fg) }
.station-band b { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.station-side { display:none; flex:none; place-items:center; width:28px; height:28px; padding:0; cursor:pointer }.station-side[aria-expanded=true] { color:var(--fg2-status-info-fg); border-color:var(--fg2-status-info-border) }
/* Too narrow for three columns: the graph stays, the other two open over it below its bar. */
@container (max-width: 760px) {
  .station-columns { grid-template-columns:minmax(0, 1fr) }
  .station-side { display:inline-grid }
  .station-columns .station-left,.station-columns .station-right { display:none; position:absolute; top:45px; bottom:0; z-index:1; width:min(280px, 88%); box-sizing:border-box; background:var(--fg2-panel) }
  .station-columns.has-sync .station-left,.station-columns.has-sync .station-right { top:89px }
  .station-left { left:0 }.station-right { right:0 }
  .station-columns[data-side=left] .station-left,.station-columns[data-side=right] .station-right { display:flex }
}
/* The graph's bar has two lines here. */
@container (max-width: 560px) {
  .station-columns .station-left,.station-columns .station-right { top:89px }
  .station-columns.has-sync .station-left,.station-columns.has-sync .station-right { top:133px }
}
/* A phone's window already takes the whole screen. */
html[data-device^='phone'] .station-fill { display:none }
/* 32px buttons with a centred 44px area. */
html[data-device]:not([data-device='desktop']) .station-side,
html[data-device]:not([data-device='desktop']) .station-act { position:relative; min-width:32px; min-height:32px }
html[data-device]:not([data-device='desktop']) .station-side::after,
html[data-device]:not([data-device='desktop']) .station-act::after { content:''; position:absolute; top:50%; left:50%; width:max(100%, 44px); height:max(100%, 44px); transform:translate(-50%, -50%) }
</style>
