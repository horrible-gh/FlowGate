<template>
  <ModelessShell ref="shell" :open="open" :minimized="minimized" :fill-screen="filled" :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="360" :min-height="280" kind-color="#52b788" @update:minimized="minimized = $event" @close="emit('close')">
    <template #header>{{ word('title') }}</template>
    <template #actions>
      <IconButton v-if="!minimized" class="station-fill" :label="word(filled ? 'unfill' : 'fill')" :title="word(filled ? 'unfill' : 'fill')" size="sm" data-modeless-action="fill" data-test="station-fill" @mousedown.stop @click="filled = !filled"><GitIcon :name="filled ? 'shrink' : 'grow'" /></IconButton>
    </template>
    <section class="station" data-test="git-station">
      <div class="station-columns" :data-side="side">
        <div class="station-left">
          <div class="station-row"><input v-model="search" type="search" :placeholder="word('find')" :aria-label="word('find')" /><span>{{ filtered.length }}/{{ branches.length }}</span></div>
          <p v-if="loading" role="status">{{ word('loading') }}</p>
          <div v-else class="station-list" role="listbox" :aria-label="word('branches')">
            <button v-for="row in filtered" :key="row.name" role="option" :aria-selected="selected === row.name" :disabled="busy" :title="row.name" @click="chooseBranch(row)">
              <span>{{ row.name }}</span><small>{{ kindLabel(row.kind) }}</small>
            </button>
          </div>
          <template v-if="picked">
            <div class="station-row"><b :title="picked.name">{{ picked.name }}</b></div>
            <div v-if="!readOnly && picked.canBeSource" class="station-row"><input v-model="name" :disabled="busy" :placeholder="word('name')" :aria-label="word('name')" @keydown.enter="create" /><button :disabled="busy || !name.trim()" @click="create">{{ word('create') }}</button></div>
            <div v-if="!readOnly && picked.kind === 'remote_only'" class="station-row"><button :disabled="busy" @click="importBranch">{{ word('import') }}</button></div>
          </template>
          <p v-if="notice" role="status">{{ notice }}</p>
        </div>
        <GitStationGraph
          ref="graph"
          :key="projectId ?? ''"
          :history="history"
          :pick="pick"
          :refreshing="loading || busy || reads === 'first'"
          :loading-more="reads === 'more'"
          :error="historyError"
          @refresh="load"
          @more="readMore"
          @retry="read(failedCursor)"
          @need="(sha) => seek(() => sha)"
          @pick="onPick"
        >
          <template #start>
            <button type="button" class="station-side" :aria-expanded="side === 'left'" :title="word('branches')" :aria-label="word('branches')" data-test="station-left" @click="toggleSide('left')"><GitIcon name="git" /></button>
          </template>
          <template #end>
            <button type="button" class="station-side" :aria-expanded="side === 'right'" :title="word('picked')" :aria-label="word('picked')" data-test="station-right" @click="toggleSide('right')"><GitIcon name="detail" /></button>
          </template>
        </GitStationGraph>
        <GitStationDetail class="station-right" :pick="pick" :history="history" :branches="branches" @open-flow="openFlow" />
      </div>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../components/ui/IconButton.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import GitIcon from './GitIcon.vue'
import GitStationDetail from './GitStationDetail.vue'
import GitStationGraph from './GitStationGraph.vue'
import { fetchStationBranches, fetchStationHistory, createStationBranch, importStationBranch, gitErrorOf, type StationBranch } from './api'
import { pickedSha, type StationPick } from './stationGraph'
import { joinHistory, type StationFlow, type StationHistory } from './stationWire'
const props = defineProps<{ open: boolean; projectId: string | null; readOnly: boolean }>()
const emit = defineEmits<{ close: []; changed: [] }>()
const { t } = useI18n({ useScope: 'global' })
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
const branches = ref<StationBranch[]>([])
const selected = ref('')
const search = ref('')
const name = ref('')
const notice = ref('')
const loading = ref(false)
const running = ref(new Set<string>())
const busy = computed(() => !!props.projectId && running.value.has(props.projectId))
let generation = 0
let disposed = false
const picked = computed(() => branches.value.find(row => row.name === selected.value))
const filtered = computed(() => branches.value.filter(row => row.name.toLowerCase().includes(search.value.toLowerCase()))
  .sort((a,b) => Number(b.name === selected.value) - Number(a.name === selected.value) || Number(b.kind === 'base') - Number(a.kind === 'base') || a.name.localeCompare(b.name)))
const kindLabel = (kind: string) => word(kind === 'base' ? 'base' : kind === 'local' ? 'local' : kind === 'remote_only' ? 'remote' : 'work')
const current = (at: number, project: string) => !disposed && props.open && generation === at && props.projectId === project
function failure(error: unknown) { return word(gitErrorOf(error).status === 403 ? 'denied' : 'failed') }
async function load() {
  const project = props.projectId
  if (!props.open || !project || busy.value) return
  const at = ++generation
  loading.value = true; notice.value = ''; restarts = 0
  void read(null)
  try {
    const rows = await fetchStationBranches(project)
    if (!current(at, project)) return
    branches.value = rows
    if (!rows.some(row => row.name === selected.value)) selected.value = rows.find(row => row.kind === 'base')?.name ?? rows[0]?.name ?? ''
    if (!pick.value && picked.value) pick.value = pickOfBranch(picked.value)
  } catch (error) { if (current(at, project)) { branches.value = []; notice.value = failure(error) } }
  finally { if (current(at, project)) loading.value = false }
}
async function mutate(action: 'create' | 'import') {
  const project = props.projectId
  const row = picked.value
  if (!props.open || !project || !row || props.readOnly || busy.value || loading.value) return
  if (action === 'create' && (!row.canBeSource || !name.value.trim())) return
  if (action === 'import' && row.kind !== 'remote_only') return
  const at = generation
  running.value.add(project); notice.value = ''
  try {
    const next = action === 'create' ? name.value.trim() : row.name
    if (action === 'create') await createStationBranch(project, next, row.name)
    else await importStationBranch(project, row.name)
    if (!current(at, project)) return
    selected.value = next; name.value = ''; running.value.delete(project)
    pick.value = { kind: 'branch', name: next, remote: false }
    const refreshed = load()
    const refreshGeneration = generation
    await refreshed
    if (current(refreshGeneration, project)) { notice.value = word('done'); emit('changed') }
  } catch (error) { if (current(at, project)) notice.value = failure(error) }
  finally {
    const wasRunning = running.value.delete(project)
    if (wasRunning && !disposed && props.open && props.projectId === project && generation !== at) void load()
  }
}
const create = () => void mutate('create')
const importBranch = () => void mutate('import')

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
function pickOfBranch(row: StationBranch): StationPick {
  const flow = history.value?.flows.find(item => item.branch === row.name)
  return flow ? { kind: 'flow', groupId: flow.groupId } : { kind: 'branch', name: row.name, remote: row.kind === 'remote_only' }
}
async function chooseBranch(row: StationBranch): Promise<void> {
  selected.value = row.name
  const chosen = pickOfBranch(row)
  pick.value = chosen
  const sha = await seek(() => (history.value ? pickedSha(history.value, chosen) : null))
  if (sha && pick.value === chosen) await graph.value?.goTo(sha)
}
function onPick(next: StationPick): void {
  pick.value = next
  if (next.kind === 'branch' && branches.value.some(row => row.name === next.name)) selected.value = next.name
}
/** Show the Flow in the Designer; the window steps aside to the title bar, or it would cover it. */
function openFlow(flow: StationFlow): void {
  window.dispatchEvent(new CustomEvent('fg:open_flow', { detail: { flowId: flow.groupId, flowName: flow.title || flow.groupId } }))
  minimized.value = true
}

watch(() => [props.open, props.projectId], () => {
  generation++; branches.value = []; selected.value = ''; search.value = ''; name.value = ''; notice.value = ''; loading.value = false; minimized.value = false
  filled.value = false; side.value = undefined; pick.value = null
  history.value = null; reads.value = ''; historyError.value = ''; reading = null
  if (props.open) { fitOnOpen(); void load() }
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; generation++ })
</script>

<style scoped>
.station { height:100%; container-type:inline-size; color:var(--fg2-text); font-family:var(--fg2-font); font-size:var(--fg2-fs-sub) }
.station-columns { position:relative; display:grid; grid-template:minmax(0, 1fr) / 230px minmax(0, 1fr) 240px; height:100%; border:1px solid var(--fg2-line); border-radius:var(--fg2-control-radius); overflow:hidden }
.station-left { display:flex; flex-direction:column; gap:10px; min-width:0; min-height:0; padding:10px; border-right:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
.station-right { border-left:1px solid var(--fg2-line); background:var(--fg2-inset-bg) }
.station-row { display:flex; align-items:center; gap:8px; min-width:0 }.station-row b { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex:1 }
.station input { min-width:0; flex:1; padding:6px }.station input,.station-row button,.station-list button,.station-side { background:var(--fg2-control-surface-flat); color:var(--fg2-control-fg); border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); font:inherit }.station-row button { padding:5px 8px; cursor:pointer }.station button:disabled { opacity:var(--fg2-control-disabled-opacity-strong); cursor:default }
.station-list { flex:1; min-height:0; overflow:auto }.station-list button { display:flex; align-items:center; gap:8px; width:100%; height:28px; padding:0 8px; border:0; background:none; text-align:left; cursor:pointer }.station-list button[aria-selected=true] { background:var(--fg2-splitter-active-bg); color:var(--fg2-text) }.station-list span { flex:1; overflow:hidden; white-space:nowrap; text-overflow:ellipsis }.station-list small { color:var(--fg2-muted) }.station p { margin:0 }
.station-side { display:none; flex:none; place-items:center; width:28px; height:28px; padding:0; cursor:pointer }.station-side[aria-expanded=true] { color:var(--fg2-status-info-fg); border-color:var(--fg2-status-info-border) }
/* Too narrow for three columns: the graph stays, the other two open over it below its bar. */
@container (max-width: 760px) {
  .station-columns { grid-template-columns:minmax(0, 1fr) }
  .station-side { display:inline-grid }
  .station-columns .station-left,.station-columns .station-right { display:none; position:absolute; top:45px; bottom:0; z-index:1; width:min(280px, 88%); box-sizing:border-box; background:var(--fg2-panel) }
  .station-left { left:0 }.station-right { right:0 }
  .station-columns[data-side=left] .station-left,.station-columns[data-side=right] .station-right { display:flex }
}
/* The graph's bar has two lines here. */
@container (max-width: 560px) {
  .station-columns .station-left,.station-columns .station-right { top:89px }
}
/* A phone's window already takes the whole screen. */
html[data-device^='phone'] .station-fill { display:none }
/* inputs 44px; branch rows 34px (whole row); other buttons 32px with a centred 44px area. */
html[data-device]:not([data-device='desktop']) .station input { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .station-list button { min-height:34px }
html[data-device]:not([data-device='desktop']) .station-side,
html[data-device]:not([data-device='desktop']) .station-row button { position:relative; min-width:32px; min-height:32px }
html[data-device]:not([data-device='desktop']) .station-side::after,
html[data-device]:not([data-device='desktop']) .station-row button::after { content:''; position:absolute; top:50%; left:50%; width:max(100%, 44px); height:max(100%, 44px); transform:translate(-50%, -50%) }
</style>
