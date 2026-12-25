import { onScopeDispose, ref, watch, type Ref } from 'vue'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { useSelfHeal } from '@shared/selfHeal'
import {
  useProjectStore,
  type FlowAiActivity,
  type FlowFileNode,
  type FlowRef,
  type ProjectGitStatus,
} from '@/features/project'
import { toStatusMap, type ChangeState } from './fileExplorerModel'

// data adapter between the File Explorer and the
// features/project store. Nothing here talks to the server directly:
//   tree      -> loadFlowFileTree     (Flow worktree, untracked included)
//   Base/slot -> loadProjectGitStatus (project Base branch + writable slot)
//   changes   -> loadFlowChanges      (merge-base..worktree, '?' = new, compared with the Flow's
//                                      parent branch; once all merged, what the Flow brought in)
//   AI        -> loadFlowAiActivity   (an AI run owns the Flow's group)
//
// Base branch contract: the server compares with the Flow's own work base and names it in the answer;
// there is no default branch name anywhere in this feature. When the project has no Base, or the
// answer names no branch, the change state becomes `unresolved` and the UI must not present it as a
// comparison result.

/** The server's code of a refused read (`loadError` keeps the transport error as `cause`). */
function refusalCode(error: unknown): string | undefined {
  const cause = (error as { cause?: { response?: { data?: { error?: { code?: string } } } } } | null)?.cause
  return cause?.response?.data?.error?.code
}

export function useFlowFileExplorer(projectId: Ref<string | null>, flow: Ref<FlowRef | null>) {
  const projectStore = useProjectStore()

  const nodes = ref<FlowFileNode[]>([])
  const branch = ref<string | null>(null)
  const commit = ref<string | null>(null)
  const loading = ref(false)
  // Blocking (nothing rendered yet) vs non-blocking (a refresh failed over a rendered tree).
  const error = ref(false)
  const refreshError = ref(false)
  const changes = ref<ChangeState>({ kind: 'idle' })
  const slotWritable = ref(false)
  // `aiActivityKnown=false` (the lookup failed) locks mutation just like a running AI does:
  // write access has to be proven for the current scope, never assumed.
  const aiBusy = ref(false)
  const aiActivityKnown = ref(false)

  // Which project+flow the rendered `nodes` belong to. A reload for a DIFFERENT scope must
  // not keep the previous scope's tree on failure (stale-tree rule).
  const renderedKey = ref<string | null>(null)
  let seq = 0

  const scopeKey = (pid: string, gid: string) => `${pid}:${gid}`

  // Fail closed: anything but an explicit writable slot for THIS group is readonly.
  function readSlot(status: ProjectGitStatus | null, gid: string) {
    const slot = status?.slots.find((s) => s.groupId === gid)
    slotWritable.value = slot?.writable === true
  }

  function readActivity(result: PromiseSettledResult<FlowAiActivity>) {
    aiActivityKnown.value = result.status === 'fulfilled'
    aiBusy.value = result.status === 'fulfilled' && result.value.active
  }

  function resetScope() {
    nodes.value = []
    branch.value = null
    commit.value = null
    renderedKey.value = null
    slotWritable.value = false
    aiBusy.value = false
    aiActivityKnown.value = false
  }

  async function loadChanges(
    pid: string,
    gid: string,
    statusResult: PromiseSettledResult<ProjectGitStatus | null>,
    stale: () => boolean,
  ) {
    if (changes.value.kind !== 'ready') changes.value = { kind: 'loading' }
    if (statusResult.status === 'rejected') {
      changes.value = { kind: 'unresolved', reason: 'base_unavailable' }
      return
    }
    if (!statusResult.value?.baseBranch) {
      changes.value = { kind: 'unresolved', reason: 'base_unconfigured' }
      return
    }
    try {
      const set = await projectStore.loadFlowChanges(pid, gid, { against: 'work_base' })
      if (stale()) return
      changes.value = set.baseBranch
        ? { kind: 'ready', basis: { base: set.baseBranch, merged: set.merged === true }, statuses: toStatusMap(set.changes) }
        : { kind: 'unresolved', reason: 'base_unknown' }
    } catch (failure) {
      if (stale()) return
      changes.value = refusalCode(failure) === 'base_not_found'
        ? { kind: 'unresolved', reason: 'base_unknown' }
        : { kind: 'error' }
    }
  }

  async function load() {
    const pid = projectId.value
    const gid = flow.value?.groupId ?? null
    const mySeq = ++seq
    const stale = () => mySeq !== seq || pid !== projectId.value || gid !== (flow.value?.groupId ?? null)
    if (!pid || !gid) {
      resetScope()
      changes.value = { kind: 'idle' }
      error.value = false
      refreshError.value = false
      loading.value = false
      return
    }
    const key = scopeKey(pid, gid)
    const silent = nodes.value.length > 0 && renderedKey.value === key
    if (!silent) {
      // A new scope inherits nothing from the previous one — least of all write access.
      resetScope()
      changes.value = { kind: 'loading' }
      loading.value = true
    }
    error.value = false

    const [treeResult, statusResult, activityResult] = await Promise.allSettled([
      projectStore.loadFlowFileTree(pid, gid),
      projectStore.loadProjectGitStatus(pid),
      projectStore.loadFlowAiActivity(gid),
    ])
    if (stale()) return
    readSlot(statusResult.status === 'fulfilled' ? statusResult.value : null, gid)
    readActivity(activityResult)
    if (treeResult.status === 'fulfilled') {
      nodes.value = treeResult.value.nodes
      branch.value = treeResult.value.branch || null
      commit.value = treeResult.value.commit
      renderedKey.value = key
      refreshError.value = false
    } else if (silent) {
      // Keep the rendered tree; report the failed refresh non-blockingly.
      refreshError.value = true
    } else {
      error.value = true
    }
    loading.value = false
    if (treeResult.status === 'rejected' && !silent) {
      changes.value = { kind: 'idle' }
      return
    }
    await loadChanges(pid, gid, statusResult, stale)
  }

  let disposed = false
  let active: { key: string; promise: Promise<void> } | null = null
  let pendingRecovery = false
  let pendingRefresh = false
  // A read of this composable is in flight (reactive twin of `active`, for useSelfHeal).
  const reading = ref(false)
  const currentKey = () => `${projectId.value}:${flow.value?.groupId}`
  const failed = () => error.value || refreshError.value || !aiActivityKnown.value ||
    changes.value.kind === 'error' ||
    (changes.value.kind === 'unresolved' && changes.value.reason === 'base_unavailable')

  function reload(): Promise<void> {
    if (disposed) return Promise.resolve()
    const key = currentKey()
    if (active?.key === key) {
      pendingRefresh = true
      return active.promise
    }
    pendingRefresh = false
    pendingRecovery = false
    const promise = load().finally(() => {
      if (active?.promise !== promise) return
      active = null
      reading.value = false
      const retry = !disposed && key === currentKey() && (pendingRefresh || (pendingRecovery && failed()))
      pendingRecovery = false
      if (retry) return reload()
    })
    active = { key, promise }
    reading.value = true
    return promise
  }

  function recover() {
    if (disposed || !projectId.value || !flow.value) return
    if (active?.key === currentKey()) {
      pendingRecovery = true
    } else if (failed()) {
      void reload()
    }
  }

  const stop = watch([projectId, () => flow.value?.groupId], ([pid], _old, cleanup) => {
    pendingRecovery = false
    pendingRefresh = false
    if (pid) cleanup(subscribeProjectEvents(pid, { events: [], event: () => {}, resync: recover }))
  }, { immediate: true, flush: 'sync' })
  onScopeDispose(() => { disposed = true; seq++; pendingRecovery = false; stop() })

  // 0060: a failed tree / change list reads again by itself (5 s, 10 s, 20 s, then every 30 s), without waiting for
  // the event stream's resync.
  useSelfHeal({
    failed: () => !!projectId.value && !!flow.value && failed(),
    busy: () => reading.value,
    reload: () => { void reload() },
  })

  return {
    nodes, branch, commit, loading, error, refreshError, changes,
    slotWritable, aiBusy, aiActivityKnown, reading, reload,
  }
}
