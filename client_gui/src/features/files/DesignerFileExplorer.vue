<template>
  <section class="dfx" :aria-label="t('gui.designer.file_explorer.title')" data-test="designer-file-explorer">
    <FileExplorerToolbar
      v-model:query="query"
      v-model:searchOpen="searchOpen"
      :refreshing="loading"
      :disabled="!resolvedProjectId || !flow"
      @refresh="reload"
    >
      <FileFilter v-if="resolvedProjectId && flow" v-model="filter" :changes="changes" />
    </FileExplorerToolbar>

    <EmptyState v-if="!resolvedProjectId" compact :title="t('gui.designer.file_explorer.no_project')" data-test="dfx-no-project" />
    <EmptyState v-else-if="!flow" compact :title="t('gui.designer.file_explorer.no_flow')" data-test="dfx-no-flow" />
    <template v-else>
      <div class="dfx-body" @contextmenu="onBlankContext">
        <FileRootRow :project-name="projectName" />
        <LoadingState v-if="loading && !nodes.length" size="sm" :label="t(reconnecting ? 'gui.designer.file_explorer.reconnecting' : 'gui.designer.file_explorer.loading')" />
        <ErrorState v-else-if="error" compact :title="t('gui.designer.file_explorer.load_failed')" data-test="dfx-load-error">
          <template #action>
            <Button variant="secondary" size="sm" data-test="dfx-retry" @click="reload">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else>
          <Alert v-if="refreshError" class="dfx-refresh-alert" tone="warning" data-test="dfx-refresh-error">
            {{ t('gui.designer.file_explorer.refresh_failed') }}
            <template #action>
              <Button variant="secondary" size="sm" data-test="dfx-refresh-retry" @click="reload">{{ t('gui.common.retry') }}</Button>
            </template>
          </Alert>
          <Alert v-if="openBlocked" class="dfx-refresh-alert" tone="warning" data-test="dfx-open-unconfirmed">
            {{ t('gui.designer.file_explorer.open_unconfirmed', { name: openBlocked.path.split('/').pop() }) }}
            <template #action>
              <Button variant="secondary" size="sm" data-test="dfx-open-retry" @click="retryOpen">{{ t('gui.common.retry') }}</Button>
            </template>
          </Alert>

          <ErrorState
            v-if="filter === 'changed' && changes.kind === 'unresolved'"
            compact
            tone="warning"
            :title="t('gui.designer.file_explorer.base_unresolved_title')"
            :message="unresolvedDetail"
            data-test="dfx-base-unresolved"
          >
            <template #action>
              <Button variant="secondary" size="sm" data-test="dfx-retry" @click="reload">{{ t('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <ErrorState
            v-else-if="filter === 'changed' && changes.kind === 'error'"
            compact
            :title="t('gui.designer.file_explorer.changes_failed')"
            data-test="dfx-changes-error"
          >
            <template #action>
              <Button variant="secondary" size="sm" data-test="dfx-retry" @click="reload">{{ t('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <LoadingState
            v-else-if="filter === 'changed' && changes.kind !== 'ready'"
            size="sm"
            :label="t('gui.designer.file_explorer.changes_loading')"
          />
          <EmptyState v-else-if="!visible.nodes.length" compact :title="emptyMessage" data-test="dfx-empty" />
          <FileTree
            v-else
            :nodes="visible.nodes"
            :statuses="shownStatuses"
            :expanded-paths="openPaths"
            :reveal-ids="visible.reveal"
            :selected-path="selected"
            :label="t('gui.designer.file_explorer.tree_label')"
            @toggle="toggleFolder"
            @select="selectNode"
            @open="requestOpen"
            @open-diff="openDiffNode"
            @context="onContext"
          />
        </template>
      </div>
    </template>

    <FileViewerWindow
      v-for="viewer in viewers"
      :key="viewer.key"
      :project-id="viewer.projectId"
      :group-id="viewer.groupId"
      :flow-name="viewer.flowName"
      :path="viewer.path"
      :version="viewer.version"
      :index="viewer.index"
      :change="viewer.change"
      @close="closeViewer(viewer.key)"
    />
  </section>
</template>

<script setup lang="ts">
// File Explorer container (Designer left Dock; the mobile file screen later). Receives the
// Project / Group / active-Flow context, owns filter / search / expansion / selection
// state, and forwards select / open / open-diff / context intents to its host.
// Opening a file (double click / Enter, or `openPath` from the host) shows it in a read-only
// viewer window (FileViewerWindow); a changed file (M / A / D) opens the Designer's existing
// Git › Confirm changes diff instead, through the context menu the Designer provides (none elsewhere).
// Which of the two a file needs is known only once the comparison with the Flow's parent branch has answered,
// so an open asked before that waits for it, and one whose comparison failed opens nothing.
//
// A Flow all merged into its parent branch differs from it in nothing: All shows no badge and opens every file in the
// viewer, and Merged (in Changed's place) lists what the Flow brought in, compared from before its merges.
//
// Project context comes from the `projectId` prop, or — when the prop is omitted — the
// current Project of features/project. The active Flow is always handed in by the host
// (`flow`), because which Flow is active is the host's decision.
//
// Mutating file actions are not offered here; a Designer that attaches them gets
// `canMutate` with every intent. It folds in the readonly/busy props, the slot's
// live-worktree flag and the Flow's AI activity, and is false whenever any of them could
// not be confirmed for the current scope (fail closed).
//
// inside the Designer a right click on a folder / file row, or on the blank tree area (the
// root folder), also goes to the Designer context menu with that node's real path and type and what this explorer
// knows of it now (expansion, canMutate, read permission, a virtual deleted node). Its Open unfolds the folder through
// the same expansion a click uses — open only, never closing. The rows keep the browser menu blocked as before.
import { computed, inject, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useProjectStore, type FlowFileNode, type FlowRef } from '@/features/project'
import { flowLabel } from '@/features/project/cardIds'
import Alert from '../../components/ui/Alert.vue'
import Button from '../../components/ui/Button.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import LoadingState from '../../components/ui/LoadingState.vue'
import FileExplorerToolbar from './FileExplorerToolbar.vue'
import FileFilter from './FileFilter.vue'
import FileRootRow from './FileRootRow.vue'
import FileTree from './FileTree.vue'
import FileViewerWindow from './FileViewerWindow.vue'
import { useFlowFileExplorer } from './useFlowFileExplorer'
import { useRequestRecovery } from '@shared/requestRecovery'
import {
  changedViewNodes, normalizePath, searchNodes, statusOf,
  type ChangeBasis, type ChangeStatus, type DesignerFileIntent, type ExplorerFilter,
} from './fileExplorerModel'

const props = withDefaults(defineProps<{
  /** Omit to follow the current Project of features/project. */
  projectId?: string | null
  flow: FlowRef | null
  readonly?: boolean
  /** Extra busy signal from the Designer (e.g. a save in progress); AI activity is read here. */
  busy?: boolean
  selectedPath?: string | null
  refreshToken?: number
  /** A tap (click) on a file opens it, as the mobile screen does; the Designer opens on a double click / Enter. */
  tapToOpen?: boolean
}>(), {
  projectId: undefined,
  readonly: false,
  busy: false,
  selectedPath: null,
  refreshToken: 0,
  tapToOpen: false,
})

const emit = defineEmits<{
  select: [intent: DesignerFileIntent]
  open: [intent: DesignerFileIntent]
  'open-diff': [intent: DesignerFileIntent & { status: ChangeStatus; baseBranch: string }]
  context: [intent: DesignerFileIntent & { event: MouseEvent }]
}>()

const { t } = useI18n()
const projectStore = useProjectStore()

const resolvedProjectId = computed<string | null>(() =>
  props.projectId !== undefined ? props.projectId : (projectStore.currentProject?.id ?? null),
)

const projectName = computed(() => {
  const pid = resolvedProjectId.value ?? ''
  return projectStore.projectNameOf(pid) || pid
})
const flowRef = computed(() => props.flow)
const {
  nodes, commit, loading, error, refreshError, changes, slotWritable, aiBusy, aiActivityKnown, reading, reload,
} = useFlowFileExplorer(resolvedProjectId, flowRef)

const reconnecting = useRequestRecovery(
  () => `${resolvedProjectId.value}:${props.flow?.groupId}`,
  () => loading.value,
  notice => notice.path === `/api/v1/projects/${encodeURIComponent(resolvedProjectId.value ?? '')}/git/groups/${encodeURIComponent(props.flow?.groupId ?? '')}/tree`,
)

const filter = ref<ExplorerFilter>('all')
const query = ref('')
const searchOpen = ref(false)
const expandedPaths = ref<Set<string>>(new Set())
// Changed / Merged opens with every folder unfolded and keeps the ones the user folded.
const collapsedPaths = ref<Set<string>>(new Set())
const selected = ref<string | null>(props.selectedPath ? normalizePath(props.selectedPath) : null)

watch(() => props.selectedPath, (path) => {
  selected.value = path ? normalizePath(path) : null
})

const busy = computed(() => props.busy || aiBusy.value)
const canMutate = computed(() => !props.readonly && slotWritable.value && aiActivityKnown.value && !busy.value)

const statuses = computed<Record<string, ChangeStatus> | null>(() =>
  changes.value.kind === 'ready' ? changes.value.statuses : null,
)
const basis = computed<ChangeBasis | null>(() => (changes.value.kind === 'ready' ? changes.value.basis : null))
/** The statuses of the shown view: All has none for a merged Flow. */
const shownStatuses = computed(() => (filter.value === 'all' && basis.value?.merged ? null : statuses.value))

const visible = computed(() => {
  const base = filter.value === 'changed' && statuses.value
    ? changedViewNodes(nodes.value, statuses.value)
    : nodes.value
  return searchNodes(base, query.value)
})

const openPaths = computed(() => {
  if (filter.value !== 'changed') return expandedPaths.value
  const folders = visible.value.nodes.filter((node) => node.type === 'folder').map((node) => normalizePath(node.path))
  return new Set(folders.filter((path) => !collapsedPaths.value.has(path)))
})

const emptyMessage = computed(() => {
  if (query.value.trim()) return t('gui.designer.file_explorer.empty_search', { query: query.value.trim() })
  if (filter.value === 'changed' && changes.value.kind === 'ready') {
    return t('gui.designer.file_explorer.empty_changed')
  }
  return t('gui.designer.file_explorer.empty_tree')
})

const unresolvedDetail = computed(() => {
  const state = changes.value
  return state.kind === 'unresolved' ? t(`gui.designer.file_explorer.base_reason.${state.reason}`) : undefined
})

function intent(node: FlowFileNode): DesignerFileIntent {
  return {
    projectId: resolvedProjectId.value ?? '',
    groupId: props.flow?.groupId ?? '',
    node,
    commit: commit.value,
    canMutate: canMutate.value,
  }
}

function toggleFolder(node: FlowFileNode) {
  const path = normalizePath(node.path)
  const paths = filter.value === 'changed' ? collapsedPaths : expandedPaths
  const next = new Set(paths.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  paths.value = next
}

function selectNode(node: FlowFileNode) {
  selected.value = normalizePath(node.path)
  emit('select', intent(node))
  if (props.tapToOpen) requestOpen(node)
}

function openNode(node: FlowFileNode) {
  selected.value = normalizePath(node.path)
  emit('open', intent(node))
  openViewer(node)
}

function openDiffNode(node: FlowFileNode, status: ChangeStatus) {
  // Only reachable from a row that has a status, i.e. while the comparison is `ready`.
  if (changes.value.kind !== 'ready') return
  selected.value = normalizePath(node.path)
  emit('open-diff', { ...intent(node), status, baseBranch: changes.value.basis.base })
  showChanges(node, status)
}

function onContext(node: FlowFileNode, event: MouseEvent) {
  emit('context', { ...intent(node), event })
  openContextMenu(event, node)
}

/** A file the tree shows now (the Changed view's virtual deleted rows included), by path. */
function shownFile(path: string): FlowFileNode | null {
  const match = (node: FlowFileNode) => node.type === 'file' && normalizePath(node.path) === path
  return visible.value.nodes.find(match) ?? nodes.value.find(match) ?? null
}

/** Opens a file of the shown tree the way a double click does — for a host's own gesture (e.g. a tap). */
function openPath(path: string): boolean {
  const node = shownFile(normalizePath(path))
  return node ? requestOpen(node) : false
}

// ── opening waits for the Base comparison ─────────────────────────────────────────────────────
// The rows appear as soon as the tree answers, before the change list does, and a row without a
// badge then only means "not known yet". So a double click / Enter / openPath decides between the
// viewer and Confirm changes only once the comparison has answered: asked earlier, the open waits for it;
// when the comparison fails (or names no usable Base) nothing opens, and a notice offers to read it
// again. Without a configured Base there is nothing to compare against, so the viewer opens.
interface OpenRequest { scope: string; path: string }
const pendingOpen = ref<OpenRequest | null>(null)
const openBlocked = ref<OpenRequest | null>(null)
const scopeOf = () => `${resolvedProjectId.value ?? ''}:${props.flow?.groupId ?? ''}`

function openDecision(): 'go' | 'wait' | 'blocked' | 'drop' {
  const state = changes.value
  if (state.kind === 'ready') return 'go'
  if (state.kind === 'unresolved' && state.reason === 'base_unconfigured') return 'go'
  if (state.kind === 'loading' || reading.value) return 'wait'
  // No scope, or the tree itself failed: no row is shown to open.
  if (state.kind === 'idle') return 'drop'
  return 'blocked'
}

/** Opens a shown file whose change status is known: Confirm changes when the view marks it changed, else the viewer. */
function openKnown(path: string): boolean {
  const node = shownFile(path)
  if (!node) return false
  const status = statusOf(shownStatuses.value, path)
  if (status) openDiffNode(node, status)
  else openNode(node)
  return true
}

function requestOpen(node: FlowFileNode): boolean {
  if (node.type !== 'file') return false
  const path = normalizePath(node.path)
  selected.value = path
  openBlocked.value = null
  const decision = openDecision()
  if (decision === 'go') return openKnown(path)
  if (decision === 'drop') return false
  pendingOpen.value = { scope: scopeOf(), path }
  // A failed comparison is read again for this open; its answer settles the request.
  if (decision === 'blocked') void reload()
  return true
}

function settlePendingOpen() {
  if (openBlocked.value && openDecision() === 'go') openBlocked.value = null
  const pending = pendingOpen.value
  if (!pending) return
  if (pending.scope !== scopeOf()) {
    pendingOpen.value = null
    return
  }
  const decision = openDecision()
  if (decision === 'wait') return
  pendingOpen.value = null
  if (decision === 'go') openKnown(pending.path)
  else if (decision === 'blocked') openBlocked.value = pending
}

function retryOpen() {
  const blocked = openBlocked.value
  openBlocked.value = null
  if (!blocked || blocked.scope !== scopeOf()) return
  pendingOpen.value = blocked
  void reload()
}

watch([changes, reading], settlePendingOpen)

// ── read-only viewer windows ──────────────────────────────────────────────────────────────────

type OpenChange = ChangeBasis & { status: ChangeStatus }
interface OpenViewer {
  key: string; projectId: string; groupId: string; flowName: string; path: string; version: number; index: number
  change: OpenChange | null
}
/** The open Flow as a comparison names it: `FNumber(Flow name)`. */
const flowName = computed(() => {
  const label = flowLabel(props.flow?.groupId)
  const name = props.flow?.name ?? ''
  return label ? `${label}(${name})` : name
})
const viewers = ref<OpenViewer[]>([])
let viewerIndex = 0

function openViewer(node: FlowFileNode, change: OpenChange | null = null) {
  const projectId = resolvedProjectId.value
  const groupId = props.flow?.groupId
  if (!projectId || !groupId || node.type !== 'file') return
  const path = normalizePath(node.path)
  const key = `${change ? 'changes' : 'file'}:${projectId}:${groupId}:${path}`
  const open = viewers.value.find((viewer) => viewer.key === key)
  if (open) {
    open.version += 1
    open.change = change
  } else {
    viewers.value = [...viewers.value, {
      key, projectId, groupId, flowName: flowName.value, path, version: 0, index: viewerIndex++, change,
    }]
  }
}

function closeViewer(key: string) {
  viewers.value = viewers.value.filter((viewer) => viewer.key !== key)
}

// ── the Designer context menu ───────────────────────────────────────────

/** What Confirm changes compares on (the shown list's) and the Flow's name in it. */
type FileCompare = ChangeBasis & { flow: string }

/** The Designer context menu's File Explorer side, provided by the Designer Shell; null elsewhere. */
interface FileContextMenu {
  file(event: MouseEvent, entry: {
    target:
      | { kind: 'folder'; projectId: string; flowId: string; path: string; commit: string | null; root: boolean }
      | { kind: 'file'; projectId: string; flowId: string; path: string; commit: string | null; change: string | null }
    available: () => {
      expanded?: boolean
      canMutate: boolean
      virtualDeleted: boolean
      canRead: boolean
      git: 'linked' | 'unavailable'
      hasChanges?: boolean
    } | null
    expand?: () => boolean
    compare?: () => FileCompare | null
    fallback?: HTMLElement | null
  }): boolean
  /** Git › Confirm changes of one file on the list's comparison; `alive` is asked again right before the read. */
  fileChanges?(target: { projectId: string; flowId: string; path: string; compare: FileCompare }, alive: () => boolean): boolean
}
const contextMenu = inject<FileContextMenu | null>(Symbol.for('flowgate.designer.contextMenu'), null)

const fileCompare = (): FileCompare | null => (basis.value ? { ...basis.value, flow: flowName.value } : null)

function showChanges(node: FlowFileNode, status: ChangeStatus) {
  const projectId = resolvedProjectId.value
  const flowId = props.flow?.groupId
  const compare = fileCompare()
  if (!projectId || !flowId || !compare) return
  // Outside the Designer (the mobile screen) the change view is a window of this explorer.
  if (!contextMenu) {
    openViewer(node, { base: compare.base, merged: compare.merged, status })
    return
  }
  if (!contextMenu.fileChanges) return
  const path = normalizePath(node.path)
  contextMenu.fileChanges({ projectId, flowId, path, compare }, () => props.flow?.groupId === flowId && !!statusOf(statuses.value, path)
    && basis.value?.base === compare.base && basis.value.merged === compare.merged)
}

/** The node as the tree shows it now (a refresh may have removed it), by path and type. */
function shownNode(path: string, type: FlowFileNode['type']): FlowFileNode | null {
  return visible.value.nodes.find((node) => normalizePath(node.path) === path && node.type === type) ?? null
}

/** What the menu needs to know of the node now; null once the tree no longer shows it. */
function menuAvailability(path: string, type: FlowFileNode['type']) {
  const node = shownNode(path, type)
  if (!node) return null
  return {
    expanded: openPaths.value.has(path) || visible.value.reveal.has(node.id),
    canMutate: canMutate.value,
    // A path the Flow deleted and committed is shown as a read-only virtual node (changedViewNodes).
    virtualDeleted: !nodes.value.some((real) => real.id === node.id),
    canRead: node.permissions.includes('read'),
    git: changes.value.kind === 'ready' ? 'linked' as const : 'unavailable' as const,
    hasChanges: !!statusOf(shownStatuses.value, path),
  }
}

function openContextMenu(event: MouseEvent, node: FlowFileNode) {
  const projectId = resolvedProjectId.value
  const flowId = props.flow?.groupId
  if (!contextMenu || !projectId || !flowId) return
  const path = normalizePath(node.path)
  const scope = { projectId, flowId, path, commit: commit.value }
  const target = node.type === 'folder'
    ? { ...scope, kind: 'folder' as const, root: false }
    : { ...scope, kind: 'file' as const, change: statusOf(shownStatuses.value, path) }
  const fallback = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  contextMenu.file(event, {
    target,
    available: () => (props.flow?.groupId === flowId ? menuAvailability(path, node.type) : null),
    expand: () => {
      const shown = shownNode(path, 'folder')
      if (!shown || openPaths.value.has(path) || visible.value.reveal.has(shown.id)) return false
      toggleFolder(shown)
      return true
    },
    compare: fileCompare,
    fallback,
  })
}

/** The blank tree area is the root folder (no Open / Rename / Delete there). */
function onBlankContext(event: MouseEvent) {
  const projectId = resolvedProjectId.value
  const flowId = props.flow?.groupId
  if (!contextMenu || !projectId || !flowId) return
  contextMenu.file(event, {
    target: { kind: 'folder', projectId, flowId, path: '', commit: commit.value, root: true },
    available: () => (props.flow?.groupId === flowId
      ? { canMutate: canMutate.value, virtualDeleted: false, canRead: true, git: changes.value.kind === 'ready' ? 'linked' : 'unavailable' }
      : null),
    fallback: event.currentTarget instanceof HTMLElement ? event.currentTarget : null,
  })
}

// A different Flow (or project) is a different tree: drop view state tied to the old one.
watch(
  () => [resolvedProjectId.value, props.flow?.groupId ?? null] as const,
  (next, prev) => {
    if (prev && (next[0] !== prev[0] || next[1] !== prev[1])) {
      expandedPaths.value = new Set()
      collapsedPaths.value = new Set()
      query.value = ''
      searchOpen.value = false
      pendingOpen.value = null
      openBlocked.value = null
      if (!props.selectedPath) selected.value = null
    }
    void reload()
  },
  { immediate: true },
)

watch(() => props.refreshToken, (next, prev) => {
  if (next !== prev) void reload()
})

// A host can also ask for a refresh (e.g. after its own save) or open a file itself.
defineExpose({ reload, openPath })
</script>

<style scoped>
.dfx {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  color: var(--fg2-text);
}

.dfx-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.dfx-refresh-alert {
  margin: 4px 8px 6px;
  padding: 8px 10px;
  font-size: 12px;
}

/* Phones and tablets: 32px retry buttons with a 44px-high ::after touch area. */
html[data-device]:not([data-device='desktop']) .dfx :deep(.ui-btn) {
  position: relative;
  min-width: 44px;
  min-height: 32px;
}

html[data-device]:not([data-device='desktop']) .dfx :deep(.ui-btn::after) {
  content: '';
  position: absolute;
  inset: -7px -1px; /* 1px border: 44px high */
}
</style>
