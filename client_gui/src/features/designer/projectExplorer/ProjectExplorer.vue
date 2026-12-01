<template>
  <!-- Designer Project Explorer.
       Shows the current Project as Project > Group > Flow and reports selection /
       activation upward. It never opens tabs, touches the Canvas, or owns the left dock's
       tab switch / collapse / resize — those belong to the Designer around it.
       inside the Designer a right click on a row goes to the Designer context menu with that
       row's real ids (Project / Group / Flow) and a check of that row against the latest tree (a re-read that removed
       it closes the menu); the selection, expansion and active Flow stay as they are. -->
  <section class="project-explorer" :aria-label="t('gui.designer.project_explorer.title')" data-test="project-explorer">
    <!-- No visible title row: the surrounding Dock tab already names this view
         . Search and refresh share one compact row. -->
    <div class="project-explorer-search" :class="{ 'is-unavailable': !projectId }">
      <!-- flowgate.v02test.0077: Enter in the search opens what an id names — the card of `F77-12` (its Flow opened,
           the card selected), else the one Flow `F77` / `77` names. A name search keeps Enter as it was (nothing). -->
      <div class="project-explorer-search-field" @keydown.enter="onSearchEnter">
        <Input
          v-model="query"
          type="text"
          :placeholder="t('gui.designer.project_explorer.search_placeholder')"
          :aria-label="t('gui.designer.project_explorer.search_placeholder')"
          :disabled="!projectId"
          data-test="project-explorer-search"
        />
        <IconButton
          v-if="isSearching"
          class="project-explorer-search-clear"
          size="sm"
          :label="t('gui.designer.project_explorer.search_clear')"
          :title="t('gui.designer.project_explorer.search_clear')"
          data-test="project-explorer-search-clear"
          @click="query = ''"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
          </svg>
        </IconButton>
      </div>
      <IconButton
        size="sm"
        :label="t('gui.designer.project_explorer.refresh')"
        :title="t('gui.designer.project_explorer.refresh')"
        :disabled="!projectId || loading || refreshing || (toolsDisabled && restoreError === null)"
        data-test="project-explorer-refresh"
        @click="refresh"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true" :class="{ 'is-spinning': refreshing }">
          <path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </IconButton>
    </div>

    <label class="project-explorer-archive-filter">
      <input v-model="includeArchived" type="checkbox" :disabled="!projectId" data-test="project-explorer-include-archived" />
      {{ t('gui.designer.archive.include') }}
    </label>

    <!-- flowgate.v02test.0077: the card a card id (`F77-12`, `flowgate.v02test.F77-12`, `#12` in the open Flow) names,
         above the tree that shows its Flow. The first one is what Enter opens; a click opens any of them. -->
    <div
      v-if="isSearching && cardMatches.length > 0"
      class="project-explorer-cards"
      data-test="project-explorer-card-results"
    >
      <div class="project-explorer-cards-head">{{ t('gui.designer.project_explorer.cards') }}</div>
      <button
        v-for="(match, index) in cardMatches"
        :key="`${match.flowId}:${match.nodeKey}`"
        type="button"
        class="project-explorer-card"
        :class="{ 'is-first': index === 0 }"
        :title="match.full"
        data-test="project-explorer-card"
        @click="openCard(match)"
      >
        <span class="project-explorer-card-id">{{ match.short }}</span>
        <span class="project-explorer-card-title">{{ match.title ?? match.full }}</span>
        <kbd v-if="index === 0" class="project-explorer-card-key">{{ t('gui.designer.project_explorer.enter_open') }}</kbd>
      </button>
    </div>

    <div class="project-explorer-body">
      <!-- flowgate.v02test.0090 F90-33 (Q 659): before 열기 there is no Project. The panel says so and its button opens
           the existing project window (the taskbar's [프로젝트 열기]); nothing is read here until a Project is open. -->
      <EmptyState
        v-if="!projectId"
        compact
        :title="t('gui.designer.project_explorer.no_project')"
        data-test="project-explorer-no-project"
      >
        <template #action>
          <Button size="sm" variant="primary" data-test="project-explorer-open-project" @click="openProjectWindow">
            {{ t('gui.designer.project_explorer.open_project') }}
          </Button>
        </template>
      </EmptyState>
      <!-- 0060: while the server is unreachable (the App Shell's banner is up) a tree that never loaded says it is
           reconnecting instead of failing; it reads again by itself (useSelfHeal). -->
      <LoadingState
        v-else-if="projectId && (loading || (error !== null && offline))"
        size="sm"
        :label="t(reconnecting || offline ? 'gui.designer.project_explorer.reconnecting' : 'gui.designer.project_explorer.loading')"
        data-test="project-explorer-loading"
      />
      <ErrorState
        v-else-if="projectId && error !== null"
        compact
        :title="t('gui.designer.project_explorer.load_failed')"
        :message="error || undefined"
        data-test="project-explorer-error"
      >
        <template #action>
          <Button size="sm" data-test="project-explorer-retry" @click="refresh">
            {{ t('gui.designer.project_explorer.retry') }}
          </Button>
        </template>
      </ErrorState>
      <template v-else-if="projectId && loaded">
        <!-- Same contract as the Dashboard explorer: a failed refresh
             rides ABOVE the tree it could not replace; the last good tree stays usable. -->
        <Alert
          v-if="shownRefreshError !== null && !offline"
          class="project-explorer-refresh-error"
          tone="warning"
          :title="t('gui.designer.project_explorer.refresh_failed')"
          data-test="project-explorer-refresh-error"
        >
          {{ shownRefreshError }}
          <template #action>
            <Button size="sm" variant="ghost" data-test="project-explorer-refresh-retry" @click="refresh">
              {{ t('gui.designer.project_explorer.retry') }}
            </Button>
          </template>
        </Alert>
        <!-- A re-read over the shown tree whose GET is being re-sent says so. -->
        <p
          v-if="refreshing && reconnecting"
          class="project-explorer-reconnecting"
          role="status"
          data-test="project-explorer-reconnecting"
        >
          {{ t('gui.designer.project_explorer.reconnecting') }}
        </p>
        <ProjectTree
          v-if="filtered.project"
          :project="filtered.project"
          :expanded-ids="expandedIds"
          :selection="selection"
          :active-flow-id="activeFlowId ?? null"
          :label="t('gui.designer.project_explorer.title')"
          @toggle="toggle"
          @select-project="onSelectProject"
          @select-group="onSelectGroup"
          @select-flow="onSelectFlow"
          @activate-flow="onActivateFlow"
          @context="onContext"
        />
        <EmptyState
          v-else
          compact
          :title="t('gui.designer.project_explorer.no_results')"
          data-test="project-explorer-no-results"
        />
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRequestRecovery } from '@shared/requestRecovery'
import { useSelfHeal } from '@shared/selfHeal'
import { connectionLost } from '@shared/connectionStatus'
import Alert from '../../../components/ui/Alert.vue'
import Button from '../../../components/ui/Button.vue'
import EmptyState from '../../../components/ui/EmptyState.vue'
import ErrorState from '../../../components/ui/ErrorState.vue'
import IconButton from '../../../components/ui/IconButton.vue'
import Input from '../../../components/ui/Input.vue'
import LoadingState from '../../../components/ui/LoadingState.vue'
import { useProjectStore, type CardRefMatch, type GroupTreeNode } from '@/features/project'
import ProjectTree from './ProjectTree.vue'
import {
  buildExplorerProject,
  filterExplorerProject,
  parseExplorerId,
  projectNodeId,
  type ExplorerFlow,
  type ExplorerGroup,
  type ExplorerProject,
  type ExplorerSelection,
  type ExplorerStateRequest,
  type ProjectExplorerFlowEvent,
  type ProjectExplorerGroupEvent,
} from './projectExplorerTree'

const props = withDefaults(
  defineProps<{
    /** Project to show. Omitted (undefined) = follow the app's current Project. */
    projectId?: string | null
    /** The Flow the Designer currently has open. Owned by the Designer, not by this part. */
    activeFlowId?: string | null
    /** Bump to force a refresh from the parent (e.g. a tree change event). */
    refreshToken?: number
    /** Show final-approved / discarded Flows too (the Dashboard's "show" variant). */
    includeTerminal?: boolean
    /**
     * Makes the refresh button unavailable while the tree stays usable (the earlier implementation: the Designer's
     * initial state with no work target). The search stays available whenever a Project is open
     * (0044). Set by the Designer, not by this part.
     */
    toolsDisabled?: boolean
    /**
     * the Designer's File menu asks this part to select a row and open /
     * close rows (Group / Flow Open, Group Close). Applied once per request (`seq`); the
     * selection it sets is reported upward like a click.
     */
    request?: ExplorerStateRequest | null
    /**
     * the Designer's own read of this Project's tree failed (the F5 restore's complete
     * tree; '' = no server message). Shown like a failed refresh over the usable tree, and its retry is the refresh,
     * whose new tree is the Designer's cue to read again. Set by the Designer, not by this part.
     */
    restoreError?: string | null
  }>(),
  {
    projectId: undefined,
    activeFlowId: null,
    refreshToken: 0,
    includeTerminal: false,
    toolsDisabled: false,
    request: null,
    restoreError: null,
  },
)

const emit = defineEmits<{
  'select-group': [payload: ProjectExplorerGroupEvent]
  'select-flow': [payload: ProjectExplorerFlowEvent]
  'activate-flow': [payload: ProjectExplorerFlowEvent]
  /** Every change of the user's selection, including the reset on a Project change. */
  'update:selection': [selection: ExplorerSelection]
  /** every change of the open Groups (their ids), including the reset on a Project change. */
  'update:expanded': [groupIds: string[]]
}>()

const { t } = useI18n()
const projectStore = useProjectStore()

// The Designer has no Project concept of its own: by default this is the app's
// current Project from features/project.
const projectId = computed<string | null>(() =>
  props.projectId === undefined ? projectStore.currentProjectId : props.projectId,
)

// The canonical flat tree, exactly as the project store returns it. Everything the user
// sees is derived from this + the query; nothing else is stored.
const nodes = ref<GroupTreeNode[]>([])
const loaded = ref(false)
const loading = ref(false)
const refreshing = ref(false)
// `error` blocks because nothing is on screen yet; `refreshError` does not, because a tree
// is already rendered and stays usable (same split as the Dashboard explorer).
const error = ref<string | null>(null)
const refreshError = ref<string | null>(null)
const shownRefreshError = computed(() => refreshError.value ?? props.restoreError)
// 0060: the App Shell shows one banner while the server is unreachable; this part keeps its last tree quietly.
const offline = computed(() => connectionLost.value)

// While the tree's GET is being re-sent (shared/api.ts GET retry) the first load and a
// refresh say "다시 연결하는 중…" instead of only spinning, like the File tab. Cleared when the read ends or the
// Project changes.
const reconnecting = useRequestRecovery(
  () => projectId.value ?? '',
  () => loading.value || refreshing.value,
  (notice) => !!projectId.value && notice.path === `/api/v1/projects/${encodeURIComponent(projectId.value)}/groups/tree`,
)

const includeArchived = ref(false)
const query = ref('')
const isSearching = computed(() => query.value.trim().length > 0)

// The user's own pick, never derived from the Project context (0039 0001-R §4): opening the
// Designer on a Project shows its tree with nothing selected and no current mark; only a
// click / key on a row sets this, and a Project change clears it again.
// flowgate.v02.0040: the one exception is the user's own "열기" in the Project Dialog — that
// is an explicit choice, handed over once through the store (see the Project watch below).
// the Designer's File menu (Group / Flow Open, recent items, a new Group / Flow,
// Group Close) sets it too, through the `request` prop — also the user's own choice.
const selection = ref<ExplorerSelection>(null)

// Reported upward so the Designer can tell "nothing chosen yet" from a chosen target
//. Only changes are reported: entering the Designer emits nothing.
watch(selection, (next) => emit('update:selection', next))

// flowgate.v02test.0090 F90-33 (Q 659): the no-Project state's button opens the same project window as the taskbar's
// [프로젝트 열기] (DesignerShell onTaskbarPin). The window reads the list itself; 열기 there sets the current Project.
function openProjectWindow() {
  projectStore.openDialog({ window: true })
}

const rootNodeId = computed(() => (projectId.value ? projectNodeId(projectId.value) : null))
const projectName = computed(() =>
  projectStore.projects.find((p) => p.id === projectId.value)?.name ?? projectId.value,
)

const displayProject = computed<ExplorerProject | null>(() =>
  loaded.value ? buildExplorerProject(nodes.value, rootNodeId.value, projectName.value) : null,
)

// flowgate.v02test.0077: `#12` names a card of the Flow the Designer has open, so that Flow is the search's context.
const filtered = computed(() => filterExplorerProject(displayProject.value, query.value, { contextFlowId: props.activeFlowId ?? null }))

// ── Card ids (flowgate.v02test.0077, 0005-T §4) ─────────────────────────────
// A card id is resolved by the server (the exact match of the document search, 0004-TR §3.4); the tree itself only
// knows Flow numbers. A read starts a moment after the last key so typing `F77-12` does not ask for `F77-1` too, and
// only the answer to the latest query is kept.
const CARD_LOOKUP_DELAY_MS = 150
const cardMatches = ref<CardRefMatch[]>([])
let cardSeq = 0
let cardTimer: ReturnType<typeof setTimeout> | null = null

function clearCardLookup() {
  cardSeq += 1
  if (cardTimer !== null) clearTimeout(cardTimer)
  cardTimer = null
  cardMatches.value = []
}

/** The Flows of this tree first (a card of a Flow this tree shows), then the rest in the server's order. */
function inTreeFirst(matches: CardRefMatch[]): CardRefMatch[] {
  const shown = new Set(displayProject.value?.groups.flatMap((group) => group.flows.map((flow) => flow.id)) ?? [])
  return [...matches.filter((m) => shown.has(m.flowId)), ...matches.filter((m) => !shown.has(m.flowId))]
}

watch(
  [query, projectId, () => props.activeFlowId],
  () => {
    clearCardLookup()
    const pid = projectId.value
    const id = parseExplorerId(query.value)
    if (!pid || !id || id.kind === 'flow') return
    const context = id.kind === 'local' ? props.activeFlowId ?? null : null
    if (id.kind === 'local' && context === null) return
    const seq = cardSeq
    const text = query.value.trim()
    cardTimer = setTimeout(() => {
      cardTimer = null
      projectStore.findCardRefs(pid, text, context).then((matches) => {
        if (seq === cardSeq) cardMatches.value = inTreeFirst(matches)
      }, () => {
        // A failed lookup shows no card; the tree's own Flow matches stay.
        if (seq === cardSeq) cardMatches.value = []
      })
    }, CARD_LOOKUP_DELAY_MS)
  },
)

/** Where a Flow is in the latest tree (the search aside), for the Group id an activation carries. */
function locateFlow(flowId: string): ExplorerFlow | null {
  for (const group of displayProject.value?.groups ?? []) {
    const flow = group.flows.find((candidate) => candidate.id === flowId)
    if (flow) return flow
  }
  return null
}

// The window event the Designer shows one card with (its Flow opened or activated, the card selected once its Graph
// is shown) — `OPEN_CARD_EVENT` of the Inspector's verification model, the same contract the `검증` line's [→] uses.
const OPEN_CARD_EVENT = 'fg:open_card'

/** Opens the card's Flow (selected here, opened by the Designer like a double click) and selects the card. */
function openCard(match: CardRefMatch) {
  const pid = projectId.value
  if (!pid) return
  const flow = locateFlow(match.flowId)
  const flowName = flow?.name ?? match.flowId
  if (flow) onActivateFlow(flow)
  window.dispatchEvent(new CustomEvent(OPEN_CARD_EVENT, {
    detail: { projectId: pid, flowId: match.flowId, nodeKey: match.nodeKey, flowName },
  }))
}

function onSearchEnter(event: KeyboardEvent) {
  if (event.isComposing) return
  const first = cardMatches.value[0]
  if (first) {
    event.preventDefault()
    openCard(first)
    return
  }
  const named = filtered.value.idMatchIds
  if (named.length !== 1) return
  const flow = locateFlow(named[0])
  if (!flow) return
  event.preventDefault()
  onActivateFlow(flow)
}

// ── Expansion ────────────────────────────────────────────────────────────────
// Local to this instance: it is view state, not project context. The Project root starts
// open; Groups start closed.
const expanded = ref<Record<string, boolean>>({})
// While a query is active the matched rows' ancestors are opened automatically. A toggle
// made during the search is remembered only for that query, so clearing it brings back
// exactly the tree the user had before searching.
const searchOverrides = ref<Record<string, boolean>>({})

// The review reported upward like the selection (only changes), so the Designer keeps the open Groups
// for an F5. The Project root and a search's per-query overrides are not part of it.
watch(expanded, (rows) => emit('update:expanded', Object.keys(rows).filter((id) => rows[id] && id !== rootNodeId.value)))

function baseExpanded(id: string): boolean {
  const value = expanded.value[id]
  return value === undefined ? id === displayProject.value?.id : value
}

function isExpanded(id: string): boolean {
  if (!isSearching.value) return baseExpanded(id)
  const override = searchOverrides.value[id]
  if (override !== undefined) return override
  return filtered.value.revealIds.has(id) || baseExpanded(id)
}

const expandedIds = computed(() => {
  const ids = new Set<string>()
  const project = filtered.value.project
  if (!project) return ids
  if (isExpanded(project.id)) ids.add(project.id)
  for (const group of project.groups) if (isExpanded(group.id)) ids.add(group.id)
  return ids
})

function toggle(id: string) {
  const next = !isExpanded(id)
  if (isSearching.value) searchOverrides.value = { ...searchOverrides.value, [id]: next }
  else expanded.value = { ...expanded.value, [id]: next }
}

watch(query, () => {
  searchOverrides.value = {}
})

function withRows(rows: Record<string, boolean>, open: readonly string[], close: readonly string[]): Record<string, boolean> {
  const next = { ...rows }
  for (const id of open) next[id] = true
  for (const id of close) next[id] = false
  return next
}

// The rows above a selected row; it is only seen when all of them are open.
function ancestorIdsOf(target: NonNullable<ExplorerSelection>): string[] {
  const project = displayProject.value
  if (!project || target.kind === 'project') return []
  if (target.kind === 'group') return [project.id]
  const group = project.groups.find((g) => g.flows.some((flow) => flow.id === target.id))
  return group ? [project.id, group.id] : [project.id]
}

// Whether the active search still shows that row (a row not in the tree yet is not shown).
function isShownUnderSearch(target: NonNullable<ExplorerSelection>): boolean {
  const project = filtered.value.project
  if (!project) return false
  if (target.kind === 'project') return project.id === target.id
  if (target.kind === 'group') return project.groups.some((group) => group.id === target.id)
  return project.groups.some((group) => group.flows.some((flow) => flow.id === target.id))
}

// an explicit open from the Designer's File menu (Project Open / Recent Project of
// the shown Project, Group / Flow Open, Recent Group / Flow, a new Group / Flow) must be seen in this
// tree. A search that hides the opened row is cleared — the same reset a Project change makes —
// and the tree returns to what it was before the search; a search that still shows the row stays.
function clearSearchHiding(target: NonNullable<ExplorerSelection>) {
  if (isSearching.value && !isShownUnderSearch(target)) query.value = ''
}

// ── Selection / activation (reported upward only) ────────────────────────────

function onSelectProject(project: ExplorerProject) {
  selection.value = { kind: 'project', id: project.id }
}

function onSelectGroup(group: ExplorerGroup) {
  selection.value = { kind: 'group', id: group.id }
  if (projectId.value) emit('select-group', { projectId: projectId.value, groupId: group.id })
}

function flowEvent(flow: ExplorerFlow): ProjectExplorerFlowEvent | null {
  if (!projectId.value) return null
  return { projectId: projectId.value, groupId: flow.groupId, flowId: flow.id, flowName: flow.name }
}

function onSelectFlow(flow: ExplorerFlow) {
  selection.value = { kind: 'flow', id: flow.id }
  const payload = flowEvent(flow)
  if (payload) emit('select-flow', payload)
}

// the Designer context menu's project tree side, provided by the Designer Shell; null elsewhere.
type ContextRowRef =
  | { kind: 'project'; projectId: string }
  | { kind: 'group'; projectId: string; groupId: string; archived?: boolean; flowTotal?: number }
  | { kind: 'flow'; projectId: string; groupId: string; flowId: string }
interface ProjectContextMenu {
  project(event: MouseEvent, row: ContextRowRef, fallback?: HTMLElement | null, alive?: () => boolean): boolean
}
const contextMenu = inject<ProjectContextMenu | null>(Symbol.for('flowgate.designer.contextMenu'), null)

/** The row is still in the latest tree of the Project (a search hiding it aside): a re-read may have removed it. */
function rowInTree(row: ContextRowRef): boolean {
  const tree = displayProject.value
  if (!tree || projectId.value !== row.projectId) return false
  if (row.kind === 'project') return true
  const group = tree.groups.find((candidate) => candidate.id === row.groupId)
  return !!group && (row.kind === 'group' || group.flows.some((flow) => flow.id === row.flowId))
}

/**
 * A right click on a row (the innermost row first), or a Group's ⋯ button (v02gui.0027: the click event, anchored at
 * the button): only the menu opens, nothing is selected or toggled.
 */
function onContext(event: MouseEvent, row: { kind: 'project' } | { kind: 'group'; group: ExplorerGroup } | { kind: 'flow'; flow: ExplorerFlow }) {
  const pid = projectId.value
  if (!contextMenu || !pid) return
  const fallback = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  const target: ContextRowRef = row.kind === 'project'
    ? { kind: 'project', projectId: pid }
    : row.kind === 'group'
      // v02gui.0027: the Group's archive state as this row shows it (the menu offers Archive Group or Restore Group).
      // v02gui.0027 (0008-T): and its server Flow count, which the Delete Group item says ahead of a delete.
      ? { kind: 'group', projectId: pid, groupId: row.group.id, archived: !!row.group.archived,
          ...(typeof row.group.flowTotal === 'number' ? { flowTotal: row.group.flowTotal } : {}) }
      : { kind: 'flow', projectId: pid, groupId: row.flow.groupId, flowId: row.flow.id }
  // The menu checks the row against the tree while it is open and again right before a command runs.
  contextMenu.project(event, target, fallback, () => rowInTree(target))
}

// Double click / Enter. The Flow is also selected (the user pointed at it), but whether it
// becomes the ACTIVE Flow is the Designer's call — it answers through `activeFlowId`.
function onActivateFlow(flow: ExplorerFlow) {
  selection.value = { kind: 'flow', id: flow.id }
  const payload = flowEvent(flow)
  if (payload) emit('activate-flow', payload)
}

// ── Loading ──────────────────────────────────────────────────────────────────
// Data comes from the project store's fetchGroupTree (cache + inflight join), the one tree
// request path v0.2 screens share. The first load may answer from the store cache;
// refresh/retry/refreshToken force a fresh read.

let requestSeq = 0

// The Project whose tree this part has switched to (set by the Project watch below). The
// explicit-open watch further down acts only for this Project, so a signal raised together
// with a Project change is left for the Project watch, whichever of the two runs first.
let shownProjectId: string | null = null

// the localized general text is the ErrorState / Alert title, rendered in
// the current locale; only the server's own diagnostic ('' when it sent none) is kept here, so the
// same failure is never shown twice and an English fallback never stands in for it.
function messageOf(err: unknown): string {
  return err instanceof Error ? err.message.trim() : ''
}

// A connection-recovery signal (resync) that arrived while a read older than the
// signal was still in flight. If that read fails, one more read follows; if it succeeds, the signal is spent.
let pendingRecovery = false
let disposed = false

async function load(force: boolean) {
  const pid = projectId.value
  if (!pid) return
  const seq = ++requestSeq
  const silent = loaded.value
  let again = false
  if (silent) refreshing.value = true
  else {
    loading.value = true
    error.value = null
  }
  try {
    const next = await projectStore.fetchGroupTree(pid, { force, includeTerminal: props.includeTerminal, includeArchived: includeArchived.value })
    if (seq !== requestSeq || pid !== projectId.value) return
    nodes.value = next
    loaded.value = true
    error.value = null
    refreshError.value = null
  } catch (err) {
    if (seq !== requestSeq || pid !== projectId.value) return
    if (silent) refreshError.value = messageOf(err)
    else error.value = messageOf(err)
    again = pendingRecovery
  } finally {
    if (seq === requestSeq) {
      loading.value = false
      refreshing.value = false
      pendingRecovery = false
    }
  }
  if (again && !disposed) refresh()
}

function refresh() {
  void load(true)
}

/** The tree is in a failed state: nothing shown (`error`) or the last refresh did not land (`refreshError`). */
function failed(): boolean {
  return error.value !== null || refreshError.value !== null
}

// 0060: a failed tree reads again by itself (5 s, 10 s, 20 s, then every 30 s) instead of waiting for a recovery
// signal that may never come. The Designer's own failed restore read counts too: its retry is this refresh.
useSelfHeal({
  failed: () => !!projectId.value && (failed() || props.restoreError !== null),
  busy: () => loading.value || refreshing.value,
  reload: refresh,
})

/**
 * The project event hub's resync (the stream reopened, or a connection signal of the
 * session). Only a failed tree is read again — a healthy tree does nothing, so a window focus never re-reads it.
 * Decided on the next tick: the Designer's own resync handler bumps `refreshToken` for the same signal, and a read
 * that started after the signal already is the recovery read, so no second GET is sent. A read older than the signal
 * that is still in flight is followed by one more read if it fails (pendingRecovery).
 */
function recover(pid: string) {
  const signalSeq = requestSeq
  void nextTick(() => {
    if (disposed || pid !== projectId.value) return
    if (requestSeq !== signalSeq) return
    if (loading.value || refreshing.value) {
      pendingRecovery = true
      return
    }
    if (failed()) refresh()
  })
}

// This part follows the connection on its own instead of relying on the Designer's
// archive-tree subscription. No event names: a group_view_refresh already reaches this part through the Designer's
// `refreshToken`, so listening to it here would read the tree twice. Re-subscribed per Project, released on unmount.
watch(
  projectId,
  (pid, _prev, onCleanup) => {
    pendingRecovery = false
    if (!pid) return
    onCleanup(projectStore.subscribeProjectEvents(pid, { events: [], event: () => {}, resync: () => recover(pid) }))
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  disposed = true
  pendingRecovery = false
  clearCardLookup()
})

watch(
  [projectId, () => props.includeTerminal, includeArchived],
  ([pid], prev) => {
    const projectChanged = !prev || prev[0] !== pid
    if (projectChanged) {
      shownProjectId = pid
      requestSeq += 1
      nodes.value = []
      loaded.value = false
      loading.value = false
      refreshing.value = false
      error.value = null
      refreshError.value = null
      selection.value = null
      expanded.value = {}
      searchOverrides.value = {}
      query.value = ''
      includeArchived.value = false
      // The Dialog's one-shot explicit-open signal: taken (and so cleared) here, and only a
      // signal for this very Project becomes the initial selection, which the selection watch
      // reports upward like a click. Without it the tree starts unselected.
      const opened = projectStore.takeExplicitOpen()
      if (pid && opened === pid) selection.value = { kind: 'project', id: projectNodeId(pid) }
    }
    if (pid) void load(!projectChanged)
  },
  { immediate: true },
)

watch(
  () => props.refreshToken,
  (next, prev) => {
    if (next !== prev) refresh()
  },
)

// flowgate.v02.0043: 열기 of the Project this part already shows (File › Project Open… / Recent
// Project from inside the Designer) changes no Project, so the Project watch above never
// runs; the one-shot signal is taken here instead and selects the Project root the same way.
// A signal for another Project is not touched: the Project watch takes it when it switches.
// A search with no result hides the root row too, so such a search is cleared first.
watch(
  () => projectStore.explicitOpenProjectId,
  (opened) => {
    if (opened === null || opened !== shownProjectId || opened !== projectId.value) return
    projectStore.takeExplicitOpen()
    const root = { kind: 'project' as const, id: projectNodeId(opened) }
    clearSearchHiding(root)
    selection.value = root
  },
)

// the Designer's request — rows to open / close (expansion is this part's
// own view state, so it is changed here by id) and the selection to set or clear. Applied as
// given even before the rows are on screen: a tree read that is still in flight (a Group /
// Flow created a moment ago) shows them selected / open when it lands. The selected row's
// ancestors are opened with it, and a search hiding it is cleared (clearSearchHiding); when
// the search stays, its per-query overrides of the requested rows are set the same way.
// a request with `reveal: false` (the F5 restore) opens only the rows it names.
watch(
  () => props.request,
  (request) => {
    if (!request) return
    const open = [...(request.expand ?? []), ...(request.select && request.reveal !== false ? ancestorIdsOf(request.select) : [])]
    const close = request.collapse ?? []
    expanded.value = withRows(expanded.value, open, close)
    if (request.select) clearSearchHiding(request.select)
    if (isSearching.value) searchOverrides.value = withRows(searchOverrides.value, open, close)
    selection.value = request.select
  },
)

defineExpose({ refresh })
</script>

<style scoped>
.project-explorer {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
}

.project-explorer-search svg.is-spinning {
  animation: project-explorer-spin 0.8s linear infinite;
}

.project-explorer-search {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px 6px 8px 8px;
}

.project-explorer-search-field {
  position: relative;
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  min-width: 0;
}

.project-explorer-search :deep(.ui-input) {
  height: var(--fg2-control-h-sm);
  padding-right: 32px;
}

.project-explorer-search-clear {
  position: absolute;
  right: 2px;
  width: 24px;
  height: 24px;
}

.project-explorer-search.is-unavailable {
  opacity: 0.46;
  filter: saturate(0.55);
}

.project-explorer-archive-filter {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 8px 6px;
  font-size: 11px;
  color: var(--fg2-muted);
}

.project-explorer-cards {
  margin: 0 8px 6px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  overflow: hidden;
}

.project-explorer-cards-head {
  padding: 3px 8px;
  border-bottom: 1px solid var(--fg2-line);
  font-size: 11px;
  color: var(--fg2-muted);
}

.project-explorer-card {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-height: 26px;
  padding: 3px 8px;
  border: 0;
  background: transparent;
  color: var(--fg2-control-fg);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.project-explorer-card:hover,
.project-explorer-card.is-first {
  background: var(--fg2-line);
  color: var(--fg2-text);
}

.project-explorer-card:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.project-explorer-card-id {
  flex: none;
  font-family: var(--fg2-font-mono, ui-monospace, SFMono-Regular, Consolas, monospace);
  font-size: 11.5px;
  color: var(--fg2-muted-2);
}

.project-explorer-card-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-explorer-card-key {
  flex: none;
  padding: 0 4px;
  border: 1px solid var(--fg2-line);
  border-radius: 4px;
  font-family: inherit;
  font-size: 10.5px;
  color: var(--fg2-muted);
}

.project-explorer-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0 4px 8px;
}

.project-explorer-refresh-error {
  margin: 0 4px 6px;
}

.project-explorer-reconnecting {
  margin: 0 8px 6px;
  font-size: 11px;
  color: var(--fg2-muted);
}

@keyframes project-explorer-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
