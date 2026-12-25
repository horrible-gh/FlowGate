<template>
  <!-- Designer Project Explorer.
       Shows the current Project as Project > Group > Flow and reports selection /
       activation upward. It never opens tabs, touches the Canvas, or owns the left dock's
       tab switch / collapse / resize — those belong to the Designer around it.
       inside the Designer a right click on a row goes to the Designer context menu with that
       row's real ids (Project / Group / Flow) and a check of that row against the latest tree (a re-read that removed
       it closes the menu); the selection, expansion and active Flow stay as they are. -->
  <section ref="sectionEl" class="project-explorer" :aria-label="t('gui.designer.project_explorer.title')" data-test="project-explorer">
    <!-- No visible title row: the surrounding Dock tab already names this view
         . Search and refresh share one compact row. -->
    <div class="project-explorer-search" :class="{ 'is-unavailable': !hasRoots }">
      <!-- Enter in the search opens what an id names — the card of `F77-12` (its Flow opened,
           the card selected), else the one Flow `F77` / `77` names. A name search keeps Enter as it was (nothing). -->
      <div class="project-explorer-search-field" @keydown.enter="onSearchEnter">
        <Input
          v-model="query"
          type="text"
          :placeholder="t('gui.designer.project_explorer.search_placeholder')"
          :aria-label="t('gui.designer.project_explorer.search_placeholder')"
          :disabled="!hasRoots"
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
        :disabled="liveRootIds.length === 0 || anyBusy || (toolsDisabled && restoreError === null)"
        data-test="project-explorer-refresh"
        @click="refresh"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true" :class="{ 'is-spinning': anyRefreshing }">
          <path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </IconButton>
    </div>

    <label class="project-explorer-archive-filter">
      <input v-model="includeArchived" type="checkbox" :disabled="!hasRoots" data-test="project-explorer-include-archived" />
      {{ t('gui.designer.archive.include') }}
    </label>

    <!-- the card a card id (`F77-12`, `flowgate.v02test.F77-12`, `#12` in the open Flow) names,
         above the tree that shows its Flow. The first one is what Enter opens; a click opens any of them. -->
    <div
      v-if="cardSearch && isSearching && cardMatches.length > 0"
      class="project-explorer-cards"
      data-test="project-explorer-card-results"
    >
      <div class="project-explorer-cards-head">{{ t('gui.designer.project_explorer.cards') }}</div>
      <!-- the same number in several open Projects: one group per Project, the active tab's Project first. -->
      <template v-for="group in cardGroups" :key="group.projectId">
        <div v-if="cardGroups.length > 1" class="project-explorer-cards-project" data-test="project-explorer-card-project">{{ group.name }}</div>
        <button
          v-for="match in group.matches"
          :key="`${match.projectId}:${match.flowId}:${match.nodeKey}`"
          type="button"
          class="project-explorer-card"
          :class="{ 'is-first': match === cardMatches[0] }"
          :title="match.full"
          data-test="project-explorer-card"
          @click="openCard(match)"
        >
          <span class="project-explorer-card-id">{{ match.short }}</span>
          <span class="project-explorer-card-title">{{ match.title ?? match.full }}</span>
          <kbd v-if="match === cardMatches[0]" class="project-explorer-card-key">{{ t('gui.designer.project_explorer.enter_open') }}</kbd>
        </button>
      </template>
    </div>

    <div class="project-explorer-body">
      <!-- before a project is opened there is no Project. The panel says so and its button opens
           the existing project window (the taskbar's [프로젝트 열기]); nothing is read here until a Project is open. -->
      <EmptyState
        v-if="!hasRoots"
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
      <template v-else-if="!multi">
        <!-- 0060: while the server is unreachable (the App Shell's banner is up) a tree that never loaded says it is
             reconnecting instead of failing; it reads again by itself (useSelfHeal). -->
        <LoadingState
          v-if="!single || single.loading || (single.error !== null && offline)"
          size="sm"
          :label="t(reconnecting || offline ? 'gui.designer.project_explorer.reconnecting' : 'gui.designer.project_explorer.loading')"
          data-test="project-explorer-loading"
        />
        <ErrorState
          v-else-if="single.error !== null"
          compact
          :title="t('gui.designer.project_explorer.load_failed')"
          :message="single.error || undefined"
          data-test="project-explorer-error"
        >
          <template #action>
            <Button size="sm" data-test="project-explorer-retry" @click="refresh">
              {{ t('gui.designer.project_explorer.retry') }}
            </Button>
          </template>
        </ErrorState>
        <template v-else-if="single.loaded">
          <!-- Same contract as the Dashboard explorer: a failed refresh
               rides ABOVE the tree it could not replace; the last good tree stays usable. -->
          <Alert
            v-if="refreshErrorOf(single) !== null && !offline"
            class="project-explorer-refresh-error"
            tone="warning"
            :title="t('gui.designer.project_explorer.refresh_failed')"
            data-test="project-explorer-refresh-error"
          >
            {{ refreshErrorOf(single) }}
            <template #action>
              <Button size="sm" variant="ghost" data-test="project-explorer-refresh-retry" @click="refresh">
                {{ t('gui.designer.project_explorer.retry') }}
              </Button>
            </template>
          </Alert>
          <!-- A re-read over the shown tree whose GET is being re-sent says so. -->
          <p
            v-if="single.refreshing && reconnecting"
            class="project-explorer-reconnecting"
            role="status"
            data-test="project-explorer-reconnecting"
          >
            {{ t('gui.designer.project_explorer.reconnecting') }}
          </p>
          <ProjectTree
            v-if="shownRoots[0]"
            :project="shownRoots[0].project"
            :expanded-ids="expandedIds"
            :selection="selection"
            :active-flow-id="activeFlowId ?? null"
            :active-subflow-key="activeSubflowKey"
            :folded-flow-ids="foldedFlowIds"
            :label="t('gui.designer.project_explorer.title')"
            :menu="rowMenu"
            :activity-of="activityMarks ? flowActivity.markOf : undefined"
            @toggle="toggle"
            @select-project="onSelectProject"
            @select-group="onSelectGroup($event, single.pid)"
            @select-flow="onSelectFlow($event, single.pid)"
            @activate-flow="onActivateFlowRow($event, single.pid)"
            @toggle-flow="toggleFlow"
            @open-subflow="(flow, subflow) => onActivateFlow(flow, single!.pid, subflow)"
            @context="(event, row) => onContext(event, row, single!.pid)"
          />
          <EmptyState
            v-else
            compact
            :title="t('gui.designer.project_explorer.no_results')"
            data-test="project-explorer-no-results"
          />
        </template>
      </template>
      <!-- one root per open Project; the active tab's Project has the left band. A folded root reads nothing. -->
      <div v-else class="project-explorer-roots" data-explorer-roots>
        <ProjectTree
          v-for="root in shownRoots"
          :key="root.pid"
          :project="root.project"
          :expanded-ids="expandedIds"
          :selection="selection"
          :active-flow-id="activeFlowId ?? null"
          :active-subflow-key="activeSubflowKey"
          :folded-flow-ids="foldedFlowIds"
          :label="root.project.name"
          :active="root.pid === projectId"
          menu
          :activity-of="activityMarks ? flowActivity.markOf : undefined"
          announce-marks
          @toggle="toggle"
          @select-project="onSelectProject"
          @select-group="onSelectGroup($event, root.pid)"
          @select-flow="onSelectFlow($event, root.pid)"
          @activate-flow="onActivateFlowRow($event, root.pid)"
          @toggle-flow="toggleFlow"
          @open-subflow="(flow, subflow) => onActivateFlow(flow, root.pid, subflow)"
          @context="(event, row) => onContext(event, row, root.pid)"
        >
          <template v-if="root.loaded && ((root.refreshError !== null && !offline) || (root.refreshing && reconnecting))" #notice>
            <li role="none" class="project-explorer-root-note">
              <Alert
                v-if="root.refreshError !== null && !offline"
                class="project-explorer-refresh-error"
                tone="warning"
                :title="t('gui.designer.project_explorer.refresh_failed')"
                data-test="project-explorer-refresh-error"
              >
                {{ root.refreshError }}
                <template #action>
                  <Button size="sm" variant="ghost" data-test="project-explorer-refresh-retry" @click="refreshRoot(root.pid)">
                    {{ t('gui.designer.project_explorer.retry') }}
                  </Button>
                </template>
              </Alert>
              <p v-else class="project-explorer-reconnecting" role="status" data-test="project-explorer-reconnecting">
                {{ t('gui.designer.project_explorer.reconnecting') }}
              </p>
            </li>
          </template>
          <template v-if="!root.loaded" #status>
            <li role="none" class="project-explorer-root-note">
              <ErrorState
                v-if="root.error !== null && !offline"
                compact
                :title="t('gui.designer.project_explorer.load_failed')"
                :message="root.error || undefined"
                data-test="project-explorer-error"
              >
                <template #action>
                  <Button size="sm" data-test="project-explorer-retry" @click="refreshRoot(root.pid)">
                    {{ t('gui.designer.project_explorer.retry') }}
                  </Button>
                </template>
              </ErrorState>
              <LoadingState
                v-else
                size="sm"
                :label="t(reconnecting || offline ? 'gui.designer.project_explorer.reconnecting' : 'gui.designer.project_explorer.loading')"
                data-test="project-explorer-loading"
              />
            </li>
          </template>
        </ProjectTree>
        <EmptyState
          v-if="shownRoots.length === 0"
          compact
          :title="t('gui.designer.project_explorer.no_results')"
          data-test="project-explorer-no-results"
        />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRequestRecovery } from '@shared/requestRecovery'
import { useSelfHeal } from '@shared/selfHeal'
import { connectionLost } from '@shared/connectionStatus'
import Alert from '@/components/ui/Alert.vue'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import IconButton from '@/components/ui/IconButton.vue'
import Input from '@/components/ui/Input.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { useProjectStore, type CardRefMatch, type FlowSubflowSummary, type GroupTreeNode } from '@/features/project'
import ProjectTree from './ProjectTree.vue'
import { findFlowRefs } from '../cardRefApi'
import { foldedProjectRoots } from './foldedProjectRoots'
import { useExplorerSubflows } from './explorerSubflows'
import { useProjectFlowActivity } from './useProjectFlowActivity'
import {
  activeProjectFirst,
  buildExplorerProject,
  filterExplorerProject,
  isExplorerIdQuery,
  normalizeExplorerQuery,
  parseExplorerId,
  projectNodeId,
  type ExplorerFlow,
  type ExplorerGroup,
  type ExplorerOpenSubflows,
  type ExplorerProject,
  type ExplorerRootRefresh,
  type ExplorerSelection,
  type ExplorerStateRequest,
  type FilteredExplorerTree,
  type ProjectExplorerFlowEvent,
  type ProjectExplorerGroupEvent,
  type ProjectExplorerRowMenuEvent,
} from './projectExplorerTree'

const props = withDefaults(
  defineProps<{
    /** Project to show. Omitted (undefined) = follow the app's current Project. With `projectIds`, the active tab's Project. */
    projectId?: string | null
    /** the open Projects, one root each. Omitted = the one Project of `projectId` (mobile and others). */
    projectIds?: readonly string[] | null
    /** The Flow the Designer currently has open. Owned by the Designer, not by this part. */
    activeFlowId?: string | null
    /** the subflow of that Flow whose inside the Designer shows; null = its main Canvas. */
    activeSubflowKey?: string | null
    /** the subflows of that Flow as its shown Graph tells them, ahead of the tree's own list. */
    openSubflows?: ExplorerOpenSubflows | null
    /** Bump to force a refresh from the parent (e.g. a tree change event). */
    refreshToken?: number
    /** Show final-approved / discarded Flows too (the Dashboard's "show" variant). */
    includeTerminal?: boolean
    /**
     * Makes the refresh button unavailable while the tree stays usable (the Designer's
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
    /** one open root to read again (a row menu changed a Project other than the active tab's). */
    rootRefresh?: ExplorerRootRefresh | null
    /**
     * the Designer's own read of this Project's tree failed (the F5 restore's complete
     * tree; '' = no server message). Shown like a failed refresh over the usable tree, and its retry is the refresh,
     * whose new tree is the Designer's cue to read again. Set by the Designer, not by this part.
     */
    restoreError?: string | null
    /**
     * whether a card id (`F77-12`, `#12`) in the search also asks the server for that card and lists it above the
     * tree (its click / Enter opens the card in the Designer). false = the search stays a Flow search only: no card
     * lookup, no card results, no card open event (the mobile Flow picker, which has no Designer to open a card in).
     * For the same reason no subflow rows either.
     */
    cardSearch?: boolean
    /** run / chat marks on the Flow rows of every open root. Off = no activity read, no event subscription. */
    activityMarks?: boolean
    /**
     * the rows' ⋯ goes up as `row-menu` instead of opening the Designer menu, which a right click no longer opens
     * either (the mobile Flow picker).
     */
    rowMenu?: boolean
  }>(),
  {
    projectId: undefined,
    projectIds: undefined,
    activeFlowId: null,
    activeSubflowKey: null,
    openSubflows: null,
    refreshToken: 0,
    includeTerminal: false,
    toolsDisabled: false,
    request: null,
    rootRefresh: null,
    restoreError: null,
    cardSearch: true,
    activityMarks: false,
    rowMenu: false,
  },
)

const emit = defineEmits<{
  'select-group': [payload: ProjectExplorerGroupEvent]
  'select-flow': [payload: ProjectExplorerFlowEvent]
  'activate-flow': [payload: ProjectExplorerFlowEvent]
  /** New group from the root of an open Project that is not the active tab's. */
  'new-group': [projectId: string]
  /** Every change of the user's selection, including the reset on a Project change. */
  'update:selection': [selection: ExplorerSelection]
  /** every change of the open Groups (their ids), including the reset on a Project change. */
  'update:expanded': [groupIds: string[]]
  /** a row's ⋯ was pressed (`rowMenu`). */
  'row-menu': [payload: ProjectExplorerRowMenuEvent]
}>()

const { t } = useI18n()
const projectStore = useProjectStore()
const sectionEl = ref<HTMLElement | null>(null)

// The Designer has no Project concept of its own: by default this is the app's
// current Project from features/project.
const projectId = computed<string | null>(() =>
  props.projectId === undefined ? projectStore.currentProjectId : props.projectId,
)

// several roots (the Designer) or the one Project of `projectId` (as before).
const multi = computed(() => props.projectIds !== undefined && props.projectIds !== null)
const rootIds = computed<string[]>(() => {
  if (multi.value) return [...props.projectIds!]
  return projectId.value ? [projectId.value] : []
})
const hasRoots = computed(() => rootIds.value.length > 0)

// ── Roots ────────────────────────────────────────────────────────────────────
// The canonical flat tree of each open Project, exactly as the project store returns it. Everything the user sees is
// derived from these + the query.
interface RootState {
  pid: string
  nodes: GroupTreeNode[]
  loaded: boolean
  loading: boolean
  refreshing: boolean
  // `error` blocks because nothing is on screen yet; `refreshError` does not, because a tree
  // is already rendered and stays usable (same split as the Dashboard explorer).
  error: string | null
  refreshError: string | null
  seq: number
  // A connection-recovery signal (resync) that arrived while a read older than the
  // signal was still in flight. If that read fails, one more read follows; if it succeeds, the signal is spent.
  pendingRecovery: boolean
}
const roots = reactive<Record<string, RootState>>({})
const single = computed<RootState | null>(() => (multi.value ? null : roots[rootIds.value[0] ?? ''] ?? null))

function newRoot(pid: string): RootState {
  return { pid, nodes: [], loaded: false, loading: false, refreshing: false, error: null, refreshError: null, seq: 0, pendingRecovery: false }
}

// The Designer's failed restore read belongs to the active tab's Project.
function refreshErrorOf(root: RootState): string | null {
  return root.refreshError ?? (root.pid === projectId.value ? props.restoreError : null)
}

// 0060: the App Shell shows one banner while the server is unreachable; this part keeps its last tree quietly.
const offline = computed(() => connectionLost.value)

const anyBusy = computed(() => rootIds.value.some((pid) => roots[pid]?.loading || roots[pid]?.refreshing))
const anyRefreshing = computed(() => rootIds.value.some((pid) => roots[pid]?.refreshing))

// While a tree's GET is being re-sent (shared/api.ts GET retry) the first load and a
// refresh say "다시 연결하는 중…" instead of only spinning, like the File tab. Cleared when the read ends or the
// Projects change.
const reconnecting = useRequestRecovery(
  () => rootIds.value.join('\n'),
  () => anyBusy.value,
  (notice) => rootIds.value.some((pid) => notice.path === `/api/v1/projects/${encodeURIComponent(pid)}/groups/tree`),
)

const includeArchived = ref(false)
const query = ref('')
const isSearching = computed(() => query.value.trim().length > 0)

// The user's own pick, never derived from the Project context: opening the
// Designer on a Project shows its tree with nothing selected and no current mark; only a
// click / key on a row sets this, and a Project change clears it again.
// the one exception is the user's own "열기" in the Project Dialog — that
// is an explicit choice, handed over once through the store (see the Project watch below).
// the Designer's File menu (Group / Flow Open, recent items, a new Group / Flow,
// Group Close) sets it too, through the `request` prop — also the user's own choice.
const selection = ref<ExplorerSelection>(null)

// Reported upward so the Designer can tell "nothing chosen yet" from a chosen target
//. Only changes are reported: entering the Designer emits nothing.
watch(selection, (next) => emit('update:selection', next))

// the no-Project state's button opens the same project window as the taskbar's
// [Open project] (DesignerShell onTaskbarPin). The window reads the list itself; Open there sets the current Project.
function openProjectWindow() {
  projectStore.openDialog({ window: true })
}

function projectNameOf(pid: string): string {
  return projectStore.projects.find((p) => p.id === pid)?.name ?? projectStore.recentProjects.find((p) => p.id === pid)?.name ?? pid
}

/** The loaded display tree of an open Project (null before its first read). */
function displayOf(pid: string): ExplorerProject | null {
  const root = roots[pid]
  const project = root?.loaded ? buildExplorerProject(root.nodes, projectNodeId(pid), projectNameOf(pid)) : null
  return project && subflows.apply(project)
}

const displays = computed(() => rootIds.value.map((pid) => ({ pid, project: displayOf(pid) })))
const treeOf = (pid: string): ExplorerProject | null => displays.value.find((display) => display.pid === pid)?.project ?? null

/** Where a Group / Flow row is: its Project and the loaded tree. */
function rootOfRow(kind: 'group' | 'flow', id: string): { pid: string; project: ExplorerProject; group: ExplorerGroup } | null {
  for (const { pid, project } of displays.value) {
    const group = project?.groups.find((g) => (kind === 'group' ? g.id === id : g.flows.some((flow) => flow.id === id)))
    if (project && group) return { pid, project, group }
  }
  return null
}

interface ShownRoot {
  pid: string
  project: ExplorerProject
  filtered: FilteredExplorerTree | null
  /** The tree has been read (else the root shows its read state in place of its Groups). */
  loaded: boolean
  /** The first read failed ('' = no server message); null = not failed. */
  error: string | null
  /** The last re-read failed over the shown tree (or the Designer's restore read, for the active tab's Project). */
  refreshError: string | null
  refreshing: boolean
}

function shownRoot(pid: string, project: ExplorerProject, filtered: FilteredExplorerTree | null): ShownRoot {
  const state = roots[pid]
  return {
    pid,
    project,
    filtered,
    loaded: !!state?.loaded,
    error: state?.error ?? null,
    refreshError: state ? refreshErrorOf(state) : null,
    refreshing: !!state?.refreshing,
  }
}

// `#12` names a card of the Flow the Designer has open, so that Flow is the search's context.
// a number search shows the active tab's Project first. A root not read yet stays while no query hides its name.
const shownRoots = computed<ShownRoot[]>(() => {
  const q = normalizeExplorerQuery(query.value)
  const list: ShownRoot[] = []
  for (const { pid, project } of displays.value) {
    if (project) {
      const filtered = filterExplorerProject(project, query.value, { contextFlowId: props.activeFlowId ?? null })
      if (filtered.project) list.push(shownRoot(pid, filtered.project, filtered))
      continue
    }
    const name = projectNameOf(pid)
    if (q && !name.toLocaleLowerCase().includes(q)) continue
    list.push(shownRoot(pid, { id: projectNodeId(pid), name, groups: [] }, null))
  }
  return isExplorerIdQuery(query.value) ? activeProjectFirst(list, (root) => root.pid, projectId.value) : list
})

// ── Card ids ─────────────────────────────
// A card id is resolved by the server (the exact match of the document search); the tree itself only
// knows Flow numbers. A read starts a moment after the last key so typing `F77-12` does not ask for `F77-1` too, and
// only the answer to the latest query is kept. Every open Project is asked; the answers are grouped by Project.
type ProjectCardMatch = CardRefMatch & { projectId: string }
const CARD_LOOKUP_DELAY_MS = 150
const cardMatches = ref<ProjectCardMatch[]>([])
let cardSeq = 0
let cardTimer: ReturnType<typeof setTimeout> | null = null

const cardGroups = computed(() => {
  const groups: { projectId: string; name: string; matches: ProjectCardMatch[] }[] = []
  for (const match of cardMatches.value) {
    const group = groups.find((g) => g.projectId === match.projectId)
    if (group) group.matches.push(match)
    else groups.push({ projectId: match.projectId, name: projectNameOf(match.projectId), matches: [match] })
  }
  return groups
})

function clearCardLookup() {
  cardSeq += 1
  if (cardTimer !== null) clearTimeout(cardTimer)
  cardTimer = null
  cardMatches.value = []
}

/** The Flows of this tree first (a card of a Flow this tree shows), then the rest in the server's order. */
function inTreeFirst(pid: string, matches: CardRefMatch[]): ProjectCardMatch[] {
  const shown = new Set(treeOf(pid)?.groups.flatMap((group) => group.flows.map((flow) => flow.id)) ?? [])
  const tagged = matches.map((m) => ({ ...m, projectId: pid }))
  return [...tagged.filter((m) => shown.has(m.flowId)), ...tagged.filter((m) => !shown.has(m.flowId))]
}

watch(
  [query, () => rootIds.value.join('\n'), projectId, () => props.activeFlowId, () => props.cardSearch],
  () => {
    clearCardLookup()
    if (!props.cardSearch) return
    const id = parseExplorerId(query.value)
    if (!hasRoots.value || !id || id.kind === 'flow') return
    const context = id.kind === 'local' ? props.activeFlowId ?? null : null
    if (id.kind === 'local' && context === null) return
    // `#12` is a card of the open Flow, so only its Project is asked.
    const pids = id.kind === 'local'
      ? (projectId.value && rootIds.value.includes(projectId.value) ? [projectId.value] : [])
      : activeProjectFirst(rootIds.value, (pid) => pid, projectId.value)
    if (pids.length === 0) return
    const seq = cardSeq
    const text = query.value.trim()
    cardTimer = setTimeout(() => {
      cardTimer = null
      void Promise.allSettled(pids.map((pid) => projectStore.findCardRefs(pid, text, context))).then((answers) => {
        if (seq !== cardSeq) return
        // A failed lookup shows no card of that Project; the tree's own Flow matches stay.
        cardMatches.value = answers.flatMap((answer, index) => (answer.status === 'fulfilled' ? inTreeFirst(pids[index], answer.value) : []))
      })
    }, CARD_LOOKUP_DELAY_MS)
  },
)

/** Where a Flow is in the latest trees (the search aside), for the Group id an activation carries. */
function locateFlow(flowId: string, pid?: string): { flow: ExplorerFlow; pid: string } | null {
  for (const display of displays.value) {
    if (pid !== undefined && display.pid !== pid) continue
    for (const group of display.project?.groups ?? []) {
      const flow = group.flows.find((candidate) => candidate.id === flowId)
      if (flow) return { flow, pid: display.pid }
    }
  }
  return null
}

// The window event the Designer shows one card with (its Flow opened or activated, the card selected once its Graph
// is shown) — `OPEN_CARD_EVENT` of the Inspector's verification model, the same contract the `Verification` line's [→] uses.
const OPEN_CARD_EVENT = 'fg:open_card'

/** Opens the card's Flow (selected here, opened by the Designer like a double click) and selects the card. */
function openCard(match: ProjectCardMatch) {
  const pid = match.projectId
  if (!pid || !props.cardSearch) return
  const located = locateFlow(match.flowId, pid)
  const flowName = located?.flow.name ?? match.flowId
  if (located) onActivateFlow(located.flow, pid)
  window.dispatchEvent(new CustomEvent(OPEN_CARD_EVENT, {
    detail: { projectId: pid, flowId: match.flowId, nodeKey: match.nodeKey, flowName },
  }))
}

function onSearchEnter(event: KeyboardEvent) {
  if (event.isComposing) return
  const first = props.cardSearch ? cardMatches.value[0] : undefined
  if (first) {
    event.preventDefault()
    openCard(first)
    return
  }
  // One Flow the number names; when several Projects have it, the one of the active tab's Project.
  const named = shownRoots.value.flatMap((root) => (root.filtered?.idMatchIds ?? []).map((flowId) => ({ flowId, pid: root.pid })))
  const own = named.filter((item) => item.pid === projectId.value)
  const target = named.length === 1 ? named[0] : own.length === 1 ? own[0] : null
  if (!target) return
  const located = locateFlow(target.flowId, target.pid)
  if (!located) return
  event.preventDefault()
  onActivateFlow(located.flow, located.pid)
}

// A Flow's subflow rows start open. Folding them is this part's own view state, apart from the open Groups the Designer
// keeps for an F5.
const foldedFlowIds = ref<ReadonlySet<string>>(new Set())

function toggleFlow(flowId: string) {
  const next = new Set(foldedFlowIds.value)
  if (!next.delete(flowId)) next.add(flowId)
  foldedFlowIds.value = next
}

// ── Expansion ────────────────────────────────────────────────────────────────
// Local to this instance: it is view state, not project context. A Project root starts
// open; Groups start closed.
const expanded = ref<Record<string, boolean>>({})
// While a query is active the matched rows' ancestors are opened automatically. A toggle
// made during the search is remembered only for that query, so clearing it brings back
// exactly the tree the user had before searching.
const searchOverrides = ref<Record<string, boolean>>({})

const rootNodeIds = computed(() => new Set(rootIds.value.map(projectNodeId)))

// The review reported upward like the selection (only changes), so the Designer keeps the open Groups
// for an F5. The Project roots and a search's per-query overrides are not part of it.
watch(expanded, (rows) => emit('update:expanded', Object.keys(rows).filter((id) => rows[id] && !id.startsWith('project:'))))

function baseExpanded(id: string): boolean {
  const value = expanded.value[id]
  return value === undefined ? rootNodeIds.value.has(id) : value
}

function isExpanded(id: string): boolean {
  if (!isSearching.value) return baseExpanded(id)
  const override = searchOverrides.value[id]
  if (override !== undefined) return override
  return shownRoots.value.some((root) => root.filtered?.revealIds.has(id)) || baseExpanded(id)
}

const expandedIds = computed(() => {
  const ids = new Set<string>()
  for (const root of shownRoots.value) {
    if (isExpanded(root.project.id)) ids.add(root.project.id)
    for (const group of root.project.groups) if (isExpanded(group.id)) ids.add(group.id)
  }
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
function ancestorIdsOf(target: NonNullable<ExplorerSelection>, madeIn?: string): string[] {
  if (target.kind === 'project') return []
  const found = rootOfRow(target.kind, target.id)
  if (found) return target.kind === 'group' ? [found.project.id] : [found.project.id, found.group.id]
  // Not in a tree yet (a Group / Flow created a moment ago): the Project it was made in, else the active tab's.
  const pid = madeIn ?? projectId.value
  return pid ? [projectNodeId(pid)] : []
}

// Whether the active search still shows that row (a row not in the tree yet is not shown).
function isShownUnderSearch(target: NonNullable<ExplorerSelection>): boolean {
  return shownRoots.value.some(({ project }) => {
    if (target.kind === 'project') return project.id === target.id
    if (target.kind === 'group') return project.groups.some((group) => group.id === target.id)
    return project.groups.some((group) => group.flows.some((flow) => flow.id === target.id))
  })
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

function onSelectGroup(group: ExplorerGroup, pid: string) {
  selection.value = { kind: 'group', id: group.id }
  emit('select-group', { projectId: pid, groupId: group.id })
}

function flowEvent(flow: ExplorerFlow, pid: string): ProjectExplorerFlowEvent {
  return { projectId: pid, groupId: flow.groupId, flowId: flow.id, flowName: flow.name }
}

function onSelectFlow(flow: ExplorerFlow, pid: string) {
  selection.value = { kind: 'flow', id: flow.id }
  emit('select-flow', flowEvent(flow, pid))
}

// the Designer context menu's project tree side, provided by the Designer Shell; null elsewhere.
type ContextRowRef =
  | { kind: 'project'; projectId: string; more?: boolean }
  | { kind: 'group'; projectId: string; groupId: string; archived?: boolean; flowTotal?: number }
  | { kind: 'flow'; projectId: string; groupId: string; flowId: string }
interface ProjectContextMenu {
  project(event: MouseEvent, row: ContextRowRef, fallback?: HTMLElement | null, alive?: () => boolean,
    actions?: { refresh: () => void; close: () => void; newGroup?: () => void }): boolean
  /** A subflow's row: the menu its card has on the Canvas (the Flow shown now only). */
  subflow?(event: MouseEvent, row: { flowId: string; nodeKey: string }, fallback?: HTMLElement | null): boolean
}
const contextMenu = inject<ProjectContextMenu | null>(Symbol.for('flowgate.designer.contextMenu'), null)

/** A Group / Flow in the latest tree of its open Project (a search hiding it aside); null once a re-read removed it. */
function groupInTree(pid: string, groupId: string): ExplorerGroup | null {
  return (rootIds.value.includes(pid) && treeOf(pid)?.groups.find((group) => group.id === groupId)) || null
}
function flowInTree(pid: string, groupId: string, flowId: string): ExplorerFlow | null {
  return groupInTree(pid, groupId)?.flows.find((flow) => flow.id === flowId) ?? null
}

function rowInTree(row: ContextRowRef): boolean {
  if (row.kind === 'project') return rootIds.value.includes(row.projectId)
  return (row.kind === 'group' ? groupInTree(row.projectId, row.groupId) : flowInTree(row.projectId, row.groupId, row.flowId)) !== null
}

/**
 * A right click on a row (the innermost row first), or a Group's / Flow's ⋯ button (the click event, anchored at
 * the button): only the menu opens, nothing is selected or toggled. a root's ⋯ button opens its menu
 * (New group · Refresh · Close project); a right click on the root opens the same menu.
 */
function onContext(
  event: MouseEvent,
  row: { kind: 'project'; project: ExplorerProject; more?: boolean } | { kind: 'group'; group: ExplorerGroup } | { kind: 'flow'; flow: ExplorerFlow; group: ExplorerGroup } | { kind: 'subflow'; flow: ExplorerFlow; subflow: FlowSubflowSummary },
  pid: string,
) {
  if (!pid || (!props.rowMenu && !contextMenu)) return
  const fallback = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  if (row.kind === 'subflow') {
    if (!props.rowMenu) contextMenu?.subflow?.(event, { flowId: row.flow.id, nodeKey: row.subflow.nodeKey }, fallback)
    return
  }
  const target: ContextRowRef = row.kind === 'project'
    ? { kind: 'project', projectId: pid, ...(row.more ? { more: true } : {}) }
    : row.kind === 'group'
      // the Group's archive state as this row shows it (the menu offers Archive Group or Restore Group).
      // and its server Flow count, which the Delete Group item says ahead of a delete.
      ? { kind: 'group', projectId: pid, groupId: row.group.id, archived: !!row.group.archived,
          ...(typeof row.group.flowTotal === 'number' ? { flowTotal: row.group.flowTotal } : {}) }
      : { kind: 'flow', projectId: pid, groupId: row.flow.groupId, flowId: row.flow.id }
  if (props.rowMenu) {
    if (event.type !== 'click' || !fallback) return
    const at = { projectId: pid, anchor: fallback, alive: () => rowInTree(target) }
    if (row.kind === 'project') emit('row-menu', { ...at, kind: 'project', project: row.project })
    else if (row.kind === 'group') emit('row-menu', { ...at, kind: 'group', group: row.group, now: () => groupInTree(pid, row.group.id) })
    else {
      const { flow, group } = row
      emit('row-menu', {
        ...at, kind: 'flow', flow, group, now: () => flowInTree(pid, flow.groupId, flow.id), mark: () => flowActivity.markOf(flow.id),
      })
    }
    return
  }
  // The menu checks the row against the tree while it is open and again right before a command runs.
  contextMenu?.project(event, target, fallback, () => rowInTree(target), {
    refresh: () => refreshRoot(pid),
    close: () => projectStore.closeProject(pid),
    newGroup: () => emit('new-group', pid),
  })
}


// Double click / Enter. The Flow is also selected (the user pointed at it), but whether it
// becomes the ACTIVE Flow is the Designer's call — it answers through `activeFlowId`.
// the Flow's own Project goes with it (CenterFlowOpenRequest.projectId).
// a subflow row opens the Flow on that subflow's inside.
function onActivateFlow(flow: ExplorerFlow, pid: string, subflow?: FlowSubflowSummary) {
  selection.value = { kind: 'flow', id: flow.id }
  emit('activate-flow', { ...flowEvent(flow, pid), ...(subflow ? { subflowKey: subflow.nodeKey, subflowName: subflow.name } : {}) })
}

/** The Flow row itself: from the inside of one of its subflows it goes back to the main Canvas. */
function onActivateFlowRow(flow: ExplorerFlow, pid: string) {
  selection.value = { kind: 'flow', id: flow.id }
  const inside = flow.id === props.activeFlowId && props.activeSubflowKey
  emit('activate-flow', { ...flowEvent(flow, pid), ...(inside ? { subflowKey: null } : {}) })
}

// ── Loading ──────────────────────────────────────────────────────────────────
// Data comes from the project store's fetchGroupTree (cache + inflight join), the one tree
// request path v0.2 screens share. The first load may answer from the store cache;
// refresh/retry/refreshToken force a fresh read. Only an open (unfolded) root reads its tree and follows its
// Project's connection; folding it stops both.

// The Project whose tree this part has switched to (one-Project mode, set by the Project watch below). The
// explicit-open watch further down acts only for this Project, so a signal raised together
// with a Project change is left for the Project watch, whichever of the two runs first.
let shownProjectId: string | null = null

// the localized general text is the ErrorState / Alert title, rendered in
// the current locale; only the server's own diagnostic ('' when it sent none) is kept here, so the
// same failure is never shown twice and an English fallback never stands in for it.
function messageOf(err: unknown): string {
  return err instanceof Error ? err.message.trim() : ''
}

let disposed = false

async function load(pid: string, force: boolean) {
  const root = roots[pid]
  if (!root) return
  const seq = ++root.seq
  const silent = root.loaded
  let again = false
  if (silent) root.refreshing = true
  else {
    root.loading = true
    root.error = null
  }
  try {
    const next = await projectStore.fetchGroupTree(pid, { force, includeTerminal: props.includeTerminal, includeArchived: includeArchived.value })
    if (roots[pid] !== root || seq !== root.seq) return
    root.nodes = next
    subflows.treeRead()
    root.loaded = true
    root.error = null
    root.refreshError = null
  } catch (err) {
    if (roots[pid] !== root || seq !== root.seq) return
    if (silent) root.refreshError = messageOf(err)
    else root.error = messageOf(err)
    again = root.pendingRecovery
  } finally {
    if (seq === root.seq) {
      root.loading = false
      root.refreshing = false
      root.pendingRecovery = false
    }
  }
  if (again && !disposed) refreshRoot(pid)
}

// The roots that read their tree and follow their Project's connection: the open ones (a search can open one).
// The one Project of one-Project mode always does, as before.
const liveRootIds = computed(() => (multi.value ? rootIds.value.filter((pid) => isExpanded(projectNodeId(pid))) : rootIds.value))

// Follows the same roots as the tree, and before the tree reads below.
const flowActivity = useProjectFlowActivity(() => liveRootIds.value, () => props.activityMarks)

const subflows = useExplorerSubflows({
  shown: () => props.cardSearch,
  open: () => props.openSubflows,
  live: () => liveRootIds.value,
  nodes: (pid) => roots[pid]?.nodes ?? [],
  read: (pid) => refreshRoot(pid),
})

// A folded root reads nothing here; it reads fresh when it is opened.
function refreshRoot(pid: string) {
  if (liveRootIds.value.includes(pid)) void load(pid, true)
}

function refresh() {
  for (const pid of liveRootIds.value) void load(pid, true)
}

/** The tree is in a failed state: nothing shown (`error`) or the last refresh did not land (`refreshError`). */
function failed(root: RootState): boolean {
  return root.error !== null || root.refreshError !== null
}

// 0060: a failed tree reads again by itself (5 s, 10 s, 20 s, then every 30 s) instead of waiting for a recovery
// signal that may never come. The Designer's own failed restore read counts too: its retry is this refresh.
useSelfHeal({
  failed: () => liveRootIds.value.some((pid) => {
    const root = roots[pid]
    return !!root && (failed(root) || (pid === projectId.value && props.restoreError !== null))
  }),
  busy: () => anyBusy.value,
  reload: () => {
    for (const pid of liveRootIds.value) {
      const root = roots[pid]
      if (root && (failed(root) || (pid === projectId.value && props.restoreError !== null))) void load(pid, true)
    }
  },
})

/**
 * The project event hub's resync (the stream reopened, or a connection signal of the
 * session). Only a failed tree is read again — a healthy tree does nothing, so a window focus never re-reads it.
 * Decided on the next tick: the Designer's own resync handler bumps `refreshToken` for the same signal, and a read
 * that started after the signal already is the recovery read, so no second GET is sent. A read older than the signal
 * that is still in flight is followed by one more read if it fails (pendingRecovery).
 */
function recover(pid: string) {
  const root = roots[pid]
  if (!root) return
  const signalSeq = root.seq
  void nextTick(() => {
    if (disposed || roots[pid] !== root || !subscriptions.has(pid)) return
    if (root.seq !== signalSeq) return
    if (root.loading || root.refreshing) {
      root.pendingRecovery = true
      return
    }
    if (failed(root)) void load(pid, true)
  })
}

// One-Project mode: a Project change starts the tree over (selection, expansion, search, archive filter). Set up
// before the root reads below, so the new Project's first read already has the reset archive filter.
watch(
  projectId,
  (pid, prev) => {
    if (multi.value || (prev !== undefined && prev === pid)) return
    shownProjectId = pid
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
  },
  { immediate: true },
)

// This part follows the connection on its own instead of relying on the Designer's
// archive-tree subscription. No event names: a group_view_refresh already reaches this part through the Designer's
// `refreshToken`, so listening to it here would read the tree twice. One subscription per open root, released when
// the root is folded or closed, and on unmount.
const subscriptions = new Map<string, () => void>()
// Roots read once: opening one again reads it fresh (nothing followed it while it was folded).
const readOnce = new Set<string>()

function stopRoot(pid: string) {
  subscriptions.get(pid)?.()
  subscriptions.delete(pid)
  const root = roots[pid]
  if (!root) return
  root.seq += 1
  root.loading = false
  root.refreshing = false
  root.pendingRecovery = false
}

watch(
  [() => liveRootIds.value.join('\n'), () => rootIds.value.join('\n'), () => props.includeTerminal, includeArchived],
  ([key], prev) => {
    const live = key ? key.split('\n') : []
    const variantChanged = !!prev && (prev[2] !== props.includeTerminal || prev[3] !== includeArchived.value)
    for (const pid of Object.keys(roots)) {
      if (rootIds.value.includes(pid)) continue
      stopRoot(pid)
      readOnce.delete(pid)
      delete roots[pid]
    }
    for (const pid of [...subscriptions.keys()]) if (!live.includes(pid)) stopRoot(pid)
    for (const pid of live) {
      if (!roots[pid]) roots[pid] = newRoot(pid)
      if (!subscriptions.has(pid)) {
        subscriptions.set(pid, projectStore.subscribeProjectEvents(pid, { events: [], event: () => {}, resync: () => recover(pid) }))
        void load(pid, readOnce.has(pid))
        readOnce.add(pid)
      } else if (variantChanged) void load(pid, true)
    }
  },
  { immediate: true },
)

// the folded roots, so the Designer's own tree subscription (useFlowArchive) stops for them too.
const foldedHere = new Set<string>()
watch(
  [() => liveRootIds.value.join('\n'), () => rootIds.value.join('\n')],
  () => {
    const folded = multi.value ? rootIds.value.filter((pid) => !liveRootIds.value.includes(pid)) : []
    for (const pid of [...foldedHere]) {
      if (folded.includes(pid)) continue
      foldedHere.delete(pid)
      foldedProjectRoots.delete(pid)
    }
    for (const pid of folded) {
      foldedHere.add(pid)
      foldedProjectRoots.add(pid)
    }
  },
  { immediate: true },
)

// a Flow number (`F77`) is asked of every open Project. A root whose tree lacks a Flow the server names reads
// again; a folded one opens for this search.
let flowSeq = 0
let flowTimer: ReturnType<typeof setTimeout> | null = null

function clearFlowLookup() {
  flowSeq += 1
  if (flowTimer !== null) clearTimeout(flowTimer)
  flowTimer = null
}

function hasFlow(pid: string, flowId: string): boolean {
  return !!treeOf(pid)?.groups.some((group) => group.flows.some((flow) => flow.id === flowId))
}

watch([query, () => rootIds.value.join('\n')], () => {
  clearFlowLookup()
  const id = parseExplorerId(query.value)
  if (!multi.value || !id || id.kind !== 'flow') return
  const seq = flowSeq
  const text = query.value.trim()
  const pids = [...rootIds.value]
  flowTimer = setTimeout(() => {
    flowTimer = null
    void Promise.allSettled(pids.map((pid) => findFlowRefs(pid, text))).then((answers) => {
      if (seq !== flowSeq || disposed) return
      answers.forEach((answer, index) => {
        const pid = pids[index]
        if (answer.status !== 'fulfilled' || !rootIds.value.includes(pid)) return
        if (answer.value.every((flowId) => hasFlow(pid, flowId))) return
        if (liveRootIds.value.includes(pid)) {
          refreshRoot(pid)
          return
        }
        if (searchOverrides.value[projectNodeId(pid)] === false) return
        readOnce.add(pid)
        searchOverrides.value = { ...searchOverrides.value, [projectNodeId(pid)]: true }
      })
    })
  }, CARD_LOOKUP_DELAY_MS)
})

onBeforeUnmount(() => {
  disposed = true
  for (const pid of [...subscriptions.keys()]) stopRoot(pid)
  for (const pid of foldedHere) foldedProjectRoots.delete(pid)
  foldedHere.clear()
  clearCardLookup()
  clearFlowLookup()
})

// a closed root takes its selection with it.
watch(rootNodeIds, (ids) => {
  const selected = selection.value
  if (!multi.value || !selected) return
  const inOpenRoot = selected.kind === 'project' ? ids.has(selected.id) : rootOfRow(selected.kind, selected.id) !== null
  if (!inOpenRoot) selection.value = null
})

watch(
  () => props.refreshToken,
  (next, prev) => {
    if (next === prev) return
    // any open Project's change (another session's event too) bumps it, so every open root reads again.
    refresh()
  },
)

// Open of the Project this part already shows (File › Project Open… / Recent
// Project from inside the Designer) changes no Project, so the Project watch above never
// runs; the one-shot signal is taken here instead and selects the Project root the same way.
// A signal for another Project is not touched: the Project watch takes it when it switches.
// A search with no result hides the root row too, so such a search is cleared first.
// with several roots, Open adds the root (or finds the open one); the root is unfolded, selected and
// scrolled into view. No tab is closed.
// The signal can come before the new root reaches `projectIds`, so the roots are watched too.
watch(
  [() => projectStore.explicitOpenProjectId, () => rootIds.value.join('\n')],
  ([opened]) => {
    if (opened === null) return
    if (multi.value ? !rootIds.value.includes(opened) : opened !== shownProjectId || opened !== projectId.value) return
    projectStore.takeExplicitOpen()
    const root = { kind: 'project' as const, id: projectNodeId(opened) }
    clearSearchHiding(root)
    if (multi.value) expanded.value = { ...expanded.value, [root.id]: true }
    selection.value = root
    if (multi.value) {
      void nextTick(() => {
        const rows = Array.from(sectionEl.value?.querySelectorAll<HTMLElement>('[data-row-id]') ?? [])
        const row = rows.find((el) => el.dataset.rowId === root.id)
        row?.scrollIntoView({ block: 'nearest' })
      })
    }
  },
  { immediate: true },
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
    const open = [...(request.expand ?? []), ...(request.select && request.reveal !== false ? ancestorIdsOf(request.select, request.projectId) : [])]
    const close = request.collapse ?? []
    expanded.value = withRows(expanded.value, open, close)
    if (request.select) clearSearchHiding(request.select)
    if (isSearching.value) searchOverrides.value = withRows(searchOverrides.value, open, close)
    selection.value = request.select
  },
)

// that Project's root reads again; a folded root reads when it is opened.
watch(
  () => props.rootRefresh,
  (next) => {
    if (next) refreshRoot(next.projectId)
  },
)

// a Group made from another Project's root: that root opens and reads again, and the Group is selected.
function showCreatedGroup(pid: string, groupId: string) {
  if (!rootIds.value.includes(pid)) return
  const target = { kind: 'group' as const, id: groupId }
  const live = subscriptions.has(pid)
  if (!live) readOnce.add(pid)
  clearSearchHiding(target)
  expanded.value = withRows(expanded.value, [projectNodeId(pid), groupId], [])
  selection.value = target
  if (live) refreshRoot(pid)
}

defineExpose({ refresh, showCreatedGroup })
</script>

<style scoped src="./projectExplorer.css"></style>
