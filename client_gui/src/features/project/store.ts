// Project store. Minimal responsibilities only: projects, loading/error,
// current project, Dialog open/close state, list fetch, current-project change, create
// orchestration, and the public interface App/future Dialog UI consumes. Dialog-local state
// (search text, hover, create-form input, row selection) does NOT belong here — that is
// 's ProjectDialog/ProjectCreateDialog concern.
//
// Stale-response guard: every write this store performs because of an async result is
// gated by `requestEpoch`, a counter bumped by every new `fetchProjects()` call and by
// `closeDialog()`. A response only applies if its captured epoch still matches the current
// one, so a slow earlier fetch that resolves after a newer fetch (or after the Dialog
// closed) can never revert `loading`/`error`/`projects`/`currentProjectId` to a stale state,
// and it never reopens a closed Dialog.
//
// adds the current project's group tree (fetch/cache/inflight-join) here
// rather than in a Designer-only store: it is project context that the Designer Project
// Explorer and File Explorer (0024) both read. Only the canonical flat node list is cached;
// each consumer derives its own display shape and keeps its own view state (expansion,
// selection, search) locally.
//
// adds what the Designer File menu needs: the Recent Project / Group / Flow
// lists (recentStorage.ts), closing the current Project, opening a recent Project the way the
// Dialog's "열기" does, a Dialog open that asks for the create child, and the Group / Flow
// creates (api.ts) that invalidate the cached group tree of their Project.
//
// adds the Designer context menu's existing server commands: Group / Flow
// rename and Flow dispose (each invalidating the Project's cached tree, and keeping the recent lists' names — a
// disposed Flow leaves the recent Flow list), and the Flow worktree's folder / file create, download, upload and
// delete. Stateless pass-throughs like the loaders: the dialogs own their own submit / stale guards.
//
// (NR the earlier change) adds the Designer's F5 snapshot of this browser tab
// (designerSessionStorage.ts, kept per signed-in user), the Project an F5 restore sets without it counting as an
// opening (no recent entry, no explicit-open signal), and the HTTP status / network failure of a failed read.

import { readFlowArchive, changeFlowArchive, type FlowArchiveState } from './flowArchiveApi'
import { findCardRefs } from './cardRefApi'
import { readProjectFlowActivity } from './projectActivityApi'
import {
  readDesignerDockSizes,
  saveDesignerDockSizes as saveDesignerDockSizesApi,
  type DesignerDockSizesInput,
  type StoredDesignerDockSizes,
} from './designerDockSizesApi'
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { useCurrentUser } from '../../core/auth/currentUser'
import type {
  CreateFlowInput,
  WorkBaseOptions,
  FlowWorkBase,
  FlowWorkBaseUpdate,
  CreateGroupInput,
  CreateProjectInput,
  CreatedFlow,
  CreatedGroup,
  FetchGroupTreeOptions,
  GroupTreeNode,
  Project,
  RecentFlow,
  RecentGroup,
  RecentProject,
  GroupArchiveResult,
  GroupRenameResult,
} from './types'
import {
  createFlow as createFlowApi,
  createGroup as createGroupApi,
  createProject as createProjectApi,
  disposeFlow as disposeFlowApi,
  fetchActiveProjects as fetchActiveProjectsApi,
  fetchWorkBaseOptions,
  importRemoteBranch as importRemoteBranchApi,
  fetchFlowWorkBase,
  updateFlowWorkBase,
  updateGroupWorkBase,
  fetchProjectGroupTree as fetchProjectGroupTreeApi,
  renameFlow as renameFlowApi,
  renameGroup as renameGroupApi,
  setGroupArchived as setGroupArchivedApi,
  deleteGroup as deleteGroupApi,
} from './api'
import { checkFlowRevisionAdoption, lookupFlowRunCommand, reportFlowRunStart, voidFlowRunCommand } from './flowRunApi'
import {
  confirmFlowGraphRevision,
  createSourceEntry,
  deleteSourceEntry,
  downloadSourceEntry,
  loadBaseFileDiff,
  loadFlowAiActivity,
  loadFlowCanvas,
  loadFlowChanges,
  loadFlowCommandResult,
  loadFlowFileDiff,
  loadFlowFileTree,
  loadFlowGitExecution,
  loadFlowGraph,
  loadFlowRun,
  loadMergeReviewFileDiff,
  loadProjectGitStatus,
  loadSourceFileSize,
  loadSourceFileText,
  moveFlowCards,
  pauseFlowRun,
  removeFlowSubflow,
  resumeFlowRun,
  saveFlowCanvasLayout,
  saveFlowGraphDraft,
  saveFlowNodeTitle,
  setFlowLineMainline,
  deleteFlowDocument,
  sourceRefusal,
  startFlowRun,
  stopFlowRun,
  subscribeFlowCanvasChanges,
  subscribeProjectEvents,
  isProjectStreamOpen,
  suggestSlug,
  timeMachineFlowRunNode,
  uploadSourceFiles,
  validateFlowGraphDraft,
} from './storeLoaders'
import { clearStoredCurrentProjectId, writeStoredCurrentProjectId } from './currentProjectStorage'
import {
  clearDesignerSession as clearStoredDesignerSession,
  readDesignerSession as readStoredDesignerSession,
  writeDesignerSession as writeStoredDesignerSession,
  writeSharedDesignerSession as writeStoredSharedDesignerSession,
  type DesignerSessionRead,
  type DesignerSessionSnapshot,
} from './designerSessionStorage'
import {
  pushRecent,
  readRecentFlows,
  readRecentGroups,
  readRecentProjects,
  writeRecentFlows,
  writeRecentGroups,
  writeRecentProjects,
} from './recentStorage'

export interface OpenDialogOptions {
  /** Open the create child right away (the Designer's File › New Project). Admin-only downstream. */
  create?: boolean
  /** Open the list as a floating window over the Designer (its taskbar's [Open project]) instead of the modal. */
  window?: boolean
}

export const useProjectStore = defineStore('project', () => {
  const { user: optionsUser, status: optionsUserStatus } = useCurrentUser()
  const knownGitEnabled = ref<Record<string, boolean>>({})
  const optionCache = new Map<string, WorkBaseOptions>()
  const optionRequests = new Map<string, Promise<WorkBaseOptions>>()
  const optionVersions = new Map<string, number>()
  let optionsSession = 0
  const optionKey = (projectId: string) => JSON.stringify([optionsUser.value?.username ?? null, projectId])

  /** Call after Git config/base/branch/ownership/work-base changes or permission changes.
   * No argument drops every project; invalidated in-flight responses cannot refill the cache. */
  function invalidateWorkBaseOptions(projectId?: string): void {
    if (projectId === undefined) {
      knownGitEnabled.value = {}
      optionsSession += 1
      optionCache.clear()
      optionRequests.clear()
      optionVersions.clear()
    } else {
      const known = { ...knownGitEnabled.value }
      delete known[projectId]
      knownGitEnabled.value = known
      const key = optionKey(projectId)
      optionVersions.set(key, (optionVersions.get(key) ?? 0) + 1)
      optionCache.delete(key)
      optionRequests.delete(key)
    }
  }

  watch([optionsUser, optionsUserStatus], () => {
    invalidateWorkBaseOptions()
    knownGitEnabled.value = {}
  }, { deep: true, flush: 'sync' })

  function loadWorkBaseOptions(projectId: string, options: { force?: boolean } = {}): Promise<WorkBaseOptions> {
    const key = optionKey(projectId)
    const pending = optionRequests.get(key)
    if (pending) return pending
    const cached = optionCache.get(key)
    if (cached && !options.force) return Promise.resolve(cached)
    optionCache.delete(key)
    const session = optionsSession
    const version = optionVersions.get(key) ?? 0
    const request = fetchWorkBaseOptions(projectId).then((result) => {
      if (session !== optionsSession || version !== (optionVersions.get(key) ?? 0)) throw new Error('')
      knownGitEnabled.value = { ...knownGitEnabled.value, [projectId]: result.gitEnabled }
      optionCache.set(key, result)
      return result
    }).finally(() => {
      if (optionRequests.get(key) === request) optionRequests.delete(key)
    })
    optionRequests.set(key, request)
    return request
  }
  /** fetch one remote-only branch into a local tracking branch, then drop the cached options
   * so the next read lists it as an ordinary branch. Failures keep the server's status/code for the screen's words. */
  async function importRemoteBranch(projectId: string, name: string): Promise<void> {
    await importRemoteBranchApi(projectId, name)
    invalidateWorkBaseOptions(projectId)
  }
  const projects = ref<Project[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const dialogOpen = ref(false)
  // the current Project is the one the person opened with
  // the Dialog's "열기" in this app session — nothing else. It is not seeded from the stored
  // `fg_current_project_id` (written by v0.1 and by an earlier session): that id is not a
  // choice the person made here, and the Designer, which shows the current Project's tree,
  // must start without a Project until "열기". The key is still written on "열기" so v0.1
  // keeps reading it as before.
  // the active tab's Project.
  const currentProjectId = ref<string | null>(null)
  // the open Projects, in opening order (memory only).
  const openProjectIds = ref<string[]>([])

  const requestEpoch = ref(0)

  const currentProject = computed<Project | null>(() => {
    if (!currentProjectId.value) return null
    return projects.value.find((p) => p.id === currentProjectId.value) ?? null
  })

  function bumpEpoch(): number {
    requestEpoch.value += 1
    return requestEpoch.value
  }

  function applyCurrentProjectId(projectId: string | null): void {
    currentProjectId.value = projectId
    if (projectId) writeStoredCurrentProjectId(projectId)
    else clearStoredCurrentProjectId()
  }

  // the list refresh never picks a Project on its own. A current
  // Project that is still in the active list stays; one that has left it is cleared (its stored
  // id too); with no current Project there is nothing to do — the v0.1 fallback to the first
  // active project is gone, because that made a Project current (and so shown in the Designer)
  // without the person ever pressing "열기".
  function reconcileCurrentProject(): void {
    for (const projectId of openProjectIds.value) {
      if (!projects.value.some((p) => p.id === projectId)) closeProject(projectId)
    }
    if (currentProjectId.value === null) return
    if (projects.value.some((p) => p.id === currentProjectId.value)) return
    applyCurrentProjectId(null)
  }

  // adds the Project to the open list (once), without making it active.
  function addOpenProject(projectId: string): void {
    if (!openProjectIds.value.includes(projectId)) openProjectIds.value = [...openProjectIds.value, projectId]
  }

  // adds the Project to the open list (once) and makes it active; open tabs stay.
  function activateProject(projectId: string): void {
    addOpenProject(projectId)
    applyCurrentProjectId(projectId)
  }

  // takes the Project out of the open list. An active one hands over to a remaining Project — the first of
  // `tabProjectIds` (the projects of the remaining tabs) still open, else its neighbour in the list.
  function closeProject(projectId: string, tabProjectIds: readonly string[] = []): void {
    const index = openProjectIds.value.indexOf(projectId)
    if (index !== -1) openProjectIds.value = openProjectIds.value.filter((id) => id !== projectId)
    if (currentProjectId.value !== projectId) return
    const remaining = openProjectIds.value
    const next = tabProjectIds.find((id) => id !== projectId && remaining.includes(id))
      ?? remaining[Math.min(Math.max(index, 0), remaining.length - 1)] ?? null
    applyCurrentProjectId(next)
  }

  // Shared by fetchProjects() and createProject()'s post-create refresh. `epoch` is the
  // generation the caller already owns (fetchProjects mints a fresh one; createProject
  // reuses its own so the refresh can't outlive a close/reopen that happened after create
  // resolved but before this refresh finishes). `reconcile` is false for the post-create
  // refresh: creating a Project must never set currentProjectId as a side effect (the design
  // §3.6/§5.4), even when the active list was empty beforehand.
  async function refreshProjects(epoch: number, reconcile: boolean): Promise<void> {
    loading.value = true
    error.value = null
    try {
      const result = await fetchActiveProjectsApi()
      if (epoch !== requestEpoch.value) return
      projects.value = result
      if (reconcile) reconcileCurrentProject()
    } catch (err) {
      if (epoch !== requestEpoch.value) return
      projects.value = []
      // only the server's own words ('' when there are none) — ProjectList
      // shows the localized general text itself.
      error.value = err instanceof Error ? err.message.trim() : ''
    } finally {
      if (epoch === requestEpoch.value) loading.value = false
    }
  }

  async function fetchProjects(): Promise<void> {
    const epoch = bumpEpoch()
    await refreshProjects(epoch, true)
  }

  // Create orchestration only. Whether/how a caller turns the created
  // Project into a Dialog-local "selected" candidate is the earlier implementation's ProjectCreateDialog concern
  // — this store never sets currentProjectId as a side effect of creating.
  //
  // Shares `requestEpoch`/`loading` with fetchProjects so the two request kinds cannot
  // corrupt each other's generation: bumping the epoch here invalidates an in-flight fetch's
  // own cleanup (its `finally` epoch check will now fail), so this function's `finally` takes
  // over clearing `loading` whenever it still owns the current epoch when it settles — success
  // or failure. If a newer fetch/create/closeDialog has since taken over the epoch, this call
  // was superseded and must not touch `loading`/`error`, nor hand the caller a create result
  // the caller could mistake for the current session's outcome — it returns `null` instead.
  // This applies symmetrically to a superseded call's own createProjectApi() rejection: a
  // stale session's failure must not reach whichever Dialog session now owns the epoch, so it
  // also resolves to `null` rather than throwing. Only a rejection observed while this call
  // still owns the current epoch is a real failure and is thrown to the caller.
  //
  // The post-create list refresh reuses this same epoch (instead of letting fetchProjects
  // mint its own) so that a close/reopen landing while the refresh is still in flight is
  // detected here too: the refresh's own epoch check only protects `projects`/`loading`/
  // `error` from being overwritten, it cannot tell this function whether `created` is still
  // safe to hand back. That final safety check happens explicitly below, after the refresh
  // settles, before `created` is ever returned to the caller.
  async function createProject(input: CreateProjectInput): Promise<Project | null> {
    const epoch = bumpEpoch()
    try {
      let created: Project
      try {
        created = await createProjectApi(input)
      } catch (err) {
        // A rejection from a superseded call (close/reopen or a newer fetch/create already
        // took the epoch) is not this session's failure to surface — it must end in the same
        // invalidated-result `null` outcome as a superseded success, not throw into whichever
        // Dialog session now owns the epoch.
        if (epoch !== requestEpoch.value) return null
        throw err
      }
      if (epoch !== requestEpoch.value) return null
      await refreshProjects(epoch, false)
      if (epoch !== requestEpoch.value) return null
      return created
    } finally {
      if (epoch === requestEpoch.value) loading.value = false
    }
  }

  // ── Recent Project / Group / Flow ───────────────────────────────
  // Newest first, one entry per id, capped (recentStorage.ts). A Project is recorded when it
  // is opened ("열기" / a recent entry); Groups and Flows are recorded by the Designer when it
  // opens them. Nothing here is ever derived from the stored current Project id.
  const recentProjects = ref<RecentProject[]>(readRecentProjects())
  const recentGroups = ref<RecentGroup[]>(readRecentGroups())
  const recentFlows = ref<RecentFlow[]>(readRecentFlows())

  // a Project's name where the list is not loaded (a Designer restored after the browser reopens never opens
  // the project window): the list, then a name learned from a tree read, then the recent entry.
  const learnedProjectNames = ref<Record<string, string>>({})
  function rememberProjectName(projectId: string, name: string): void {
    if (!name || learnedProjectNames.value[projectId] === name) return
    learnedProjectNames.value = { ...learnedProjectNames.value, [projectId]: name }
  }
  function projectNameOf(projectId: string): string | null {
    return projects.value.find((project) => project.id === projectId)?.name
      || learnedProjectNames.value[projectId]
      || recentProjects.value.find((project) => project.id === projectId)?.name
      || null
  }

  function recordRecentProject(entry: RecentProject): void {
    recentProjects.value = pushRecent(recentProjects.value, { id: entry.id, name: entry.name })
    writeRecentProjects(recentProjects.value)
  }

  function recordRecentGroup(entry: RecentGroup): void {
    recentGroups.value = pushRecent(recentGroups.value, { id: entry.id, name: entry.name, projectId: entry.projectId })
    writeRecentGroups(recentGroups.value)
  }

  function recordRecentFlow(entry: RecentFlow): void {
    recentFlows.value = pushRecent(recentFlows.value, {
      id: entry.id,
      name: entry.name,
      projectId: entry.projectId,
      groupId: entry.groupId,
    })
    writeRecentFlows(recentFlows.value)
  }

  // a renamed Group / Flow keeps its place in the recent lists with the new name; a disposed
  // Flow leaves the recent Flow list (it can no longer be opened from there).
  function renameRecent(kind: 'group' | 'flow', id: string, name: string): void {
    if (kind === 'group') {
      if (!recentGroups.value.some((entry) => entry.id === id)) return
      recentGroups.value = recentGroups.value.map((entry) => (entry.id === id ? { ...entry, name } : entry))
      writeRecentGroups(recentGroups.value)
      return
    }
    if (!recentFlows.value.some((entry) => entry.id === id)) return
    recentFlows.value = recentFlows.value.map((entry) => (entry.id === id ? { ...entry, name } : entry))
    writeRecentFlows(recentFlows.value)
  }

  // a Group identifier change renames the module key, so the Group's Explorer node id
  // (`module:{project}:{identifier}`) and every Flow id of it change. Recent entries follow the new ids (same place,
  // same name); entries of other Groups are untouched.
  function rekeyRecents(groupIds: Record<string, string>, flowIds: Record<string, string>): void {
    if (recentGroups.value.some((entry) => groupIds[entry.id])) {
      recentGroups.value = recentGroups.value.map((entry) => (groupIds[entry.id] ? { ...entry, id: groupIds[entry.id] } : entry))
      writeRecentGroups(recentGroups.value)
    }
    if (recentFlows.value.some((entry) => flowIds[entry.id] || (entry.groupId && groupIds[entry.groupId]))) {
      recentFlows.value = recentFlows.value.map((entry) => ({
        ...entry,
        id: flowIds[entry.id] ?? entry.id,
        ...(entry.groupId && groupIds[entry.groupId] ? { groupId: groupIds[entry.groupId] } : {}),
      }))
      writeRecentFlows(recentFlows.value)
    }
  }

  /** a deleted Group leaves the recent Group list. */
  function forgetRecentGroup(id: string): void {
    if (!recentGroups.value.some((entry) => entry.id === id)) return
    recentGroups.value = recentGroups.value.filter((entry) => entry.id !== id)
    writeRecentGroups(recentGroups.value)
  }

  function forgetRecentFlow(id: string): void {
    if (!recentFlows.value.some((entry) => entry.id === id)) return
    recentFlows.value = recentFlows.value.filter((entry) => entry.id !== id)
    writeRecentFlows(recentFlows.value)
  }

  // The only place currentProjectId is ever assigned from a Dialog-driven "open" action
  //. Row selection alone must never call this — that distinction lives in the
  // future ProjectDialog's Dialog-local `selected` state, not in this store.
  function setCurrentProject(project: Project): void {
    activateProject(project.id)
    recordRecentProject({ id: project.id, name: project.name })
  }

  // File › Recent Project. The same "열기" as the Dialog's — the Project becomes
  // current and the one-shot explicit-open signal below is raised, so the Project Explorer
  // selects it (0040) — without needing the active list to be loaded.
  function openRecentProject(entry: RecentProject): void {
    activateProject(entry.id)
    requestExplicitOpen(entry.id)
    recordRecentProject(entry)
  }

  // File › Project Close: closeProject of the active Project; `tabProjectIds` as in closeProject.
  function closeCurrentProject(tabProjectIds: readonly string[] = []): void {
    if (currentProjectId.value === null) return
    closeProject(currentProjectId.value, tabProjectIds)
  }

  // ── Designer F5 snapshot ─────────────────────────────────────────
  // The user the snapshot belongs to; none is kept or read while nobody is signed in.
  const designerSessionOwner = computed<string | null>(() => useCurrentUser().user.value?.username ?? null)

  function readDesignerSession(): DesignerSessionRead | null {
    const owner = designerSessionOwner.value
    return owner ? readStoredDesignerSession(owner) : null
  }

  function writeDesignerSession(snapshot: DesignerSessionSnapshot, shared = true): void {
    const owner = designerSessionOwner.value
    if (owner) writeStoredDesignerSession(owner, snapshot, shared)
  }

  function writeSharedDesignerSession(snapshot: DesignerSessionSnapshot): void {
    const owner = designerSessionOwner.value
    if (owner) writeStoredSharedDesignerSession(owner, snapshot)
  }

  function clearDesignerSession(): void {
    const owner = designerSessionOwner.value
    if (owner) clearStoredDesignerSession(owner)
  }

  // ── Designer Dock sizes ────────────────────────────────────────────────────────────
  // The signed-in person's left / right / bottom Dock sizes, kept by the server (/me/ui-settings). Neither call
  // throws: null = could not be read, false = not saved.
  function loadDesignerDockSizes(): Promise<StoredDesignerDockSizes | null> {
    return readDesignerDockSizes()
  }

  function saveDesignerDockSizes(sizes: DesignerDockSizesInput): Promise<boolean> {
    return saveDesignerDockSizesApi(sizes)
  }

  // An F5 restore gives the Designer back the Project of its snapshot. Not an opening: no recent entry and no
  // explicit-open signal, so the Explorer starts unselected as on any entry (0039) until the snapshot's own
  // selection is applied.
  function restoreCurrentProject(projectId: string): void {
    activateProject(projectId)
  }

  // The HTTP status / network failure a failed read kept (api.ts / flowCanvasApi.ts); none for any other error.
  function readFailureOf(error: unknown): { status: number | null; network: boolean } {
    const mark = error as { status?: unknown; network?: unknown } | null
    return { status: typeof mark?.status === 'number' ? mark.status : null, network: mark?.network === true }
  }

  // one-shot "this Project was explicitly opened" signal for the Designer.
  // Only the Dialog's "열기" raises it (right after setCurrentProject); the Designer's Project
  // Explorer takes it on entry to start with that Project selected. Taking it clears it, so a
  // later Designer entry from the Sidebar/Dashboard card (which never raises it) still starts
  // unselected. Not persisted: it only bridges the Dialog -> Designer move.
  // readable, so an Explorer already showing that Project can react to a
  // "열기" of the same Project (File › Project Open… / Recent Project from inside the Designer).
  const explicitOpenProjectId = ref<string | null>(null)

  function requestExplicitOpen(projectId: string): void {
    explicitOpenProjectId.value = projectId
  }

  function takeExplicitOpen(): string | null {
    const projectId = explicitOpenProjectId.value
    explicitOpenProjectId.value = null
    return projectId
  }

  // ── Group tree ───────────────────────────────────────────────
  // Keyed per project + variant (pruned vs include_terminal): the two variants are different
  // node lists and must never answer for each other. Kept apart from `requestEpoch`, which
  // belongs to the Project list/Dialog session and is bumped by closeDialog().
  const groupTrees = ref<Record<string, GroupTreeNode[]>>({})
  const groupTreeInflight = new Map<string, { force: boolean; promise: Promise<GroupTreeNode[]> }>()
  const groupTreeCommitted = new Map<string, number>()
  let groupTreeOrder = 0

  const groupTreeKey = (projectId: string, includeTerminal: boolean, includeArchived = false) =>
    `${projectId}:${includeTerminal ? 'full' : 'pruned'}:${includeArchived ? 'archived' : 'visible'}`

  function getCachedGroupTree(projectId: string, includeTerminal = false, includeArchived = false): GroupTreeNode[] | undefined {
    return groupTrees.value[groupTreeKey(projectId, includeTerminal, includeArchived)]
  }

  // Answers from the cache unless `force`. A non-forced read joins any read already in flight
  // for the same key; a forced read only joins another forced one (an older non-forced read
  // may predate the change the caller wants to see). A response only replaces the cached
  // list if no later-started read already committed one, so a slow stale response can never
  // overwrite a fresher tree; it still resolves its own nodes to its own caller. A failure
  // leaves the cached list untouched (callers keep showing the last good tree).
  function fetchGroupTree(projectId: string, options: FetchGroupTreeOptions = {}): Promise<GroupTreeNode[]> {
    const force = options.force ?? false
    const includeTerminal = options.includeTerminal ?? false
    const includeArchived = options.includeArchived ?? false
    const key = groupTreeKey(projectId, includeTerminal, includeArchived)
    const cached = groupTrees.value[key]
    if (!force && cached) return Promise.resolve(cached)
    const inflight = groupTreeInflight.get(key)
    if (inflight && (!force || inflight.force)) return inflight.promise
    const order = ++groupTreeOrder
    // Assigned synchronously below, before the IIFE's first await suspends it, so the
    // `finally` (which only runs after that) always sees it.
    let promise!: Promise<GroupTreeNode[]>
    promise = (async () => {
      try {
        const nodes = await fetchProjectGroupTreeApi(projectId, { includeTerminal, includeArchived, force })
        if (order >= (groupTreeCommitted.get(key) ?? 0)) {
          groupTreeCommitted.set(key, order)
          groupTrees.value = { ...groupTrees.value, [key]: nodes }
          // The cached (reactive) list, so this caller and later cache reads hold the same
          // reference.
          return groupTrees.value[key]
        }
        return nodes
      } finally {
        if (groupTreeInflight.get(key)?.promise === promise) groupTreeInflight.delete(key)
      }
    })()
    groupTreeInflight.set(key, { force, promise })
    return promise
  }

  // a Group / Flow was created, so every cached tree of that Project is
  // stale. Dropping them makes the next non-forced read go to the server; a consumer that
  // already shows the tree re-reads with `force` on its own (the Explorer's refreshToken).
  function invalidateGroupTree(projectId: string): void {
    const next = { ...groupTrees.value }
    for (const includeTerminal of [false, true]) {
      for (const includeArchived of [false, true]) {
        const key = groupTreeKey(projectId, includeTerminal, includeArchived)
        delete next[key]
        groupTreeInflight.delete(key)
        groupTreeCommitted.set(key, ++groupTreeOrder)
      }
    }
    groupTrees.value = next
  }

  // Bumped each time the server took a Flow / Group archive or restore, whichever screen asked for it. A tree already
  // on screen (the mobile list, the tablet sidebar and drawer) watches it and reads again; dropping the cache alone
  // (invalidateGroupTree) only reaches the next read.
  const archiveRevision = ref(0)

  const archiveBusy = ref<Record<string, boolean>>({})
  const archiveRequests = new Map<string, Promise<FlowArchiveState>>()
  function setFlowArchived(projectId: string, flowId: string, archived: boolean): Promise<FlowArchiveState> {
    const existing = archiveRequests.get(flowId)
    if (existing) return existing
    archiveBusy.value = { ...archiveBusy.value, [flowId]: true }
    const request = changeFlowArchive(flowId, archived).then((result) => {
      invalidateGroupTree(projectId)
      archiveRevision.value += 1
      if (result.archived) forgetRecentFlow(flowId)
      return result
    }).finally(() => {
      archiveRequests.delete(flowId)
      const next = { ...archiveBusy.value }
      delete next[flowId]
      archiveBusy.value = next
    })
    archiveRequests.set(flowId, request)
    return request
  }

  // Settings are deliberately uncached: opening/retrying always reads server authority.
  async function loadFlowWorkBase(groupId: string): Promise<FlowWorkBase> {
    const session = optionsSession
    const versions = new Map(optionVersions)
    const result = await fetchFlowWorkBase(groupId)
    const key = optionKey(result.projectId)
    if (session === optionsSession && (versions.get(key) ?? 0) === (optionVersions.get(key) ?? 0)) {
      knownGitEnabled.value = { ...knownGitEnabled.value, [result.projectId]: result.gitEnabled }
    }
    return result
  }

  // (D): the Designer Git display read of the same work-base. Only the answer:
  // unlike loadFlowWorkBase it writes or invalidates no shared state (knownGitEnabled, the options
  // session / versions, the group trees, the project Git status), so a late, inactive or mismatched
  // answer changes nothing here. Uncached; the Git worktree session owns its staleness.
  function readFlowWorkBaseForDisplay(groupId: string): Promise<FlowWorkBase> {
    return fetchFlowWorkBase(groupId)
  }

  async function saveFlowWorkBase(projectId: string, groupId: string, input: FlowWorkBaseUpdate): Promise<void> {
    await updateFlowWorkBase(groupId, input)
    invalidateGroupTree(projectId)
    invalidateWorkBaseOptions(projectId)
  }

  // The Group's stored base branch is on its tree node, so a save drops the Project's cached trees.
  async function saveGroupWorkBase(projectId: string, moduleName: string, workBaseRef: string | null): Promise<void> {
    await updateGroupWorkBase(projectId, moduleName, workBaseRef)
    invalidateGroupTree(projectId)
  }

  // ── Group / Flow creation ──────────────────────────────────────
  // Stateless like the loaders below: the create dialogs own their own submit / stale guards.
  // The Project list session's `requestEpoch` does not gate these.
  async function createGroup(projectId: string, input: CreateGroupInput): Promise<CreatedGroup> {
    const created = await createGroupApi(projectId, input)
    invalidateGroupTree(projectId)
    return created
  }

  async function createFlow(input: CreateFlowInput): Promise<CreatedFlow> {
    const created = await createFlowApi(input)
    invalidateGroupTree(input.projectId)
    invalidateWorkBaseOptions(input.projectId)
    return created
  }

  // ── Designer context menu server commands ───────────────────────────────
  // A Group / Flow name or a dispose changes the Project's tree: its cached trees are dropped (the Explorer re-reads
  // with its refreshToken). A refusal is thrown as the api.ts Error with its `refusal`; nothing is dropped then.
  async function renameGroup(projectId: string, moduleName: string, title: string, identifier?: string): Promise<GroupRenameResult> {
    const result = await renameGroupApi(projectId, moduleName, title, identifier)
    invalidateGroupTree(projectId)
    return result
  }

  /** a Group's display-only archive / restore. Every cached tree of the Project is dropped on success. */
  async function setGroupArchived(projectId: string, moduleName: string, archived: boolean): Promise<GroupArchiveResult> {
    const result = await setGroupArchivedApi(projectId, moduleName, archived)
    invalidateGroupTree(projectId)
    archiveRevision.value += 1
    return result
  }

  /** deletes an empty Group (the server refuses one with Flows). The Project's trees are dropped. */
  async function deleteGroup(projectId: string, moduleName: string): Promise<void> {
    await deleteGroupApi(projectId, moduleName)
    invalidateGroupTree(projectId)
  }

  async function renameFlow(projectId: string, flowId: string, title: string): Promise<void> {
    await renameFlowApi(flowId, title)
    invalidateGroupTree(projectId)
  }

  async function disposeFlow(projectId: string, flowId: string, reason: string): Promise<void> {
    await disposeFlowApi(flowId, reason)
    invalidateGroupTree(projectId)
  }

  // The stateless pass-throughs (source commands; Flow file, Git, Canvas, Graph and run loaders; event subscriptions)
  // live in storeLoaders.ts and are re-exposed in the return below.

  // set by openDialog({ create: true }) and read once by ProjectDialog when it
  // opens. Not persisted; a Dialog open without the option clears it.
  const createRequested = ref(false)
  // Which form the Dialog takes (set on every open), and a count of open requests so an already open window can
  // come back to the front when it is asked for again.
  const dialogAsWindow = ref(false)
  const dialogRequest = ref(0)

  function openDialog(options: OpenDialogOptions = {}): void {
    createRequested.value = options.create === true
    dialogAsWindow.value = options.window === true
    dialogRequest.value += 1
    dialogOpen.value = true
    void fetchProjects()
  }

  function takeCreateRequest(): boolean {
    const requested = createRequested.value
    createRequested.value = false
    return requested
  }

  function closeDialog(): void {
    dialogOpen.value = false
    createRequested.value = false
    // Invalidate any fetch/create still in flight from this session and drop any loading/
    // error state it left behind — a closed Dialog shows nothing.
    bumpEpoch()
    loading.value = false
    error.value = null
  }

  return {
    projects,
    loading,
    error,
    dialogOpen,
    dialogAsWindow: computed(() => dialogAsWindow.value),
    dialogRequest: computed(() => dialogRequest.value),
    currentProject,
    // Read-only id view: `currentProject` needs the active list loaded, but a screen that
    // only needs "which project" (e.g. the Designer) must not wait for or trigger it.
    currentProjectId: computed(() => currentProjectId.value),
    openProjectIds: computed<readonly string[]>(() => openProjectIds.value),
    // Read-only views of the recent lists and the explicit-open signal.
    recentProjects: computed(() => recentProjects.value),
    recentGroups: computed(() => recentGroups.value),
    recentFlows: computed(() => recentFlows.value),
    explicitOpenProjectId: computed(() => explicitOpenProjectId.value),
    designerSessionOwner,
    fetchProjects,
    projectNameOf,
    rememberProjectName,
    createProject,
    setCurrentProject,
    openRecentProject,
    closeCurrentProject,
    closeProject,
    activateProject,
    addOpenProject,
    readDesignerSession,
    writeDesignerSession,
    writeSharedDesignerSession,
    clearDesignerSession,
    loadDesignerDockSizes,
    saveDesignerDockSizes,
    restoreCurrentProject,
    readFailureOf,
    recordRecentGroup,
    recordRecentFlow,
    renameRecent,
    rekeyRecents,
    forgetRecentGroup,
    forgetRecentFlow,
    requestExplicitOpen,
    takeExplicitOpen,
    openDialog,
    takeCreateRequest,
    closeDialog,
    loadWorkBaseOptions,
    knownGitEnabled,
    loadFlowWorkBase,
    readFlowWorkBaseForDisplay,
    saveFlowWorkBase,
    invalidateWorkBaseOptions,
    importRemoteBranch,
    readFlowArchive,
    setFlowArchived,
    archiveBusy,
    archiveRevision,
    // the card a display id (`F77-12`) names — a stateless pass-through like readFlowArchive.
    findCardRefs,
    // the run / chat state of every Flow of a Project (the project tree's marks, the open tabs' chat marks) — a stateless pass-through.
    readProjectFlowActivity,
    getCachedGroupTree,
    invalidateGroupTree,
    fetchGroupTree,
    createGroup,
    saveGroupWorkBase,
    createFlow,
    renameGroup,
    setGroupArchived,
    deleteGroup,
    renameFlow,
    disposeFlow,
    createSourceEntry,
    downloadSourceEntry,
    uploadSourceFiles,
    deleteSourceEntry,
    sourceRefusal,
    suggestSlug,
    loadProjectGitStatus,
    loadFlowFileTree,
    loadSourceFileSize,
    loadSourceFileText,
    loadFlowChanges,
    loadFlowFileDiff,
    loadFlowAiActivity,
    loadFlowGitExecution,
    loadBaseFileDiff,
    loadMergeReviewFileDiff,
    loadFlowCanvas,
    saveFlowCanvasLayout,
    saveFlowNodeTitle,
    deleteFlowDocument,
    loadFlowGraph,
    saveFlowGraphDraft,
    moveFlowCards,
    removeFlowSubflow,
    validateFlowGraphDraft,
    confirmFlowGraphRevision,
    setFlowLineMainline,
    loadFlowRun,
    checkFlowRevisionAdoption,
    startFlowRun,
    lookupFlowRunCommand,
    voidFlowRunCommand,
    reportFlowRunStart,
    pauseFlowRun,
    stopFlowRun,
    resumeFlowRun,
    loadFlowCommandResult,
    timeMachineFlowRunNode,
    subscribeFlowCanvasChanges,
    subscribeProjectEvents,
    // whether the project's shared stream is open now (the project tree's `online` read skips an open one).
    isProjectStreamOpen,
  }
})
