// F5 restore (NR the earlier change, Q #510 E-1): an F5 brings the working screen back.
// The working screen of this browser tab — the Project, its Explorer Group context (the selected row and the open
// Groups), the Flow tabs in order, the active Flow and the left / right panel tabs — is the store's Designer snapshot.
// The next entry of this tab (an F5, or the Dashboard and back) brings it back while no other Project is current.
// The selected card, Inspector, run state and drafts are not part of it; a Canvas Viewport comes back from the
// server already.
//   · The restore reads the Project's complete tree (final-approved / discarded Groups included) before it opens
//     anything; a Flow or Group not in it (deleted, or another Project's) is left out. A tree read refused with
//     403 / 404 drops the snapshot and leaves the Designer without the Project it set; a passing failure (network,
//     5xx) keeps the Project and the snapshot as they are and is shown over the Explorer's tree with its retry; the
//     restore reads again once the Explorer has read the tree again (that retry, or its refresh).
//   · Flows open as the Explorer's activation opens them, without a default node or a recent entry. A restored tab
//     whose Graph read is refused with 403 / 404 closes (and so leaves the snapshot); a passing failure stays as an
//     error tab with its retry. The saved selection is set without unfolding its Group: the open Groups are as saved.
//   · Every step after an await checks that the restore is still the current one (`restoreSeq`, its Project, its
//     user): Project Close, Designer 닫기, another Project, a logout and leaving the Designer end it, so a late answer
//     neither changes the screen nor writes or drops a snapshot.
//   · F148-6: every open Project and its tabs come back; each Project's tree is read as the active one's is (a refused
//     one, the active one too, is left out with its tabs). Read from localStorage, it says so in the restore notice.
//     Each Project made active gets its open Groups back; localStorage takes this tab's screen once it changed.
//   · What the user changed while it waited stays, even when changed back: an item the user touched (the tabs, the
//     active Flow, the Explorer selection / open Groups, a panel tab) is the user's until the restore ends, a Flow the
//     user closed is not opened again, and restored tabs go after the tabs the user opened.
//   · Saving starts when the restore ends, or at the user's first change while it waits; the saved items it has not
//     confirmed and the user has not changed are kept as `pending`, so the entry state never replaces them.
import { computed, nextTick, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { createRunResultWatch } from '@/features/ai'
import { useProjectStore, type DesignerSessionSnapshot, type DesignerSessionTab, type GroupTreeNode } from '@/features/project'
import { flowLabel } from '@/features/project/cardIds'
import type { DesignerCenterSession } from '../center/designerCenterSession'
import {
  buildExplorerProject,
  projectNodeId,
  type ExplorerSelection,
  type ExplorerStateRequest,
} from '@/features/project/explorer/projectExplorerTree'
import {
  DESIGNER_LEFT_MODES,
  DESIGNER_RIGHT_TOOLS,
  type DesignerLayoutState,
  type DesignerLeftMode,
  type DesignerRightTool,
} from './designerLayout'

export interface DesignerRestoreDeps {
  readonly center: DesignerCenterSession
  readonly layout: DesignerLayoutState
  readonly projectId: ComputedRef<string | null>
  /** The Project Explorer's selection and open Groups (update:selection / update:expanded). */
  readonly explorerSelection: Ref<ExplorerSelection>
  readonly explorerExpanded: Ref<readonly string[]>
  readonly runResult: ReturnType<typeof createRunResultWatch>
  requestExplorer(request: Omit<ExplorerStateRequest, 'seq'>): void
  menuToast(message: string | (() => string), tone: 'success' | 'warning' | 'danger'): void
}

/** The restorable items of the screen, each as one comparable value. */
interface ScreenItems {
  readonly tabs: string
  readonly active: string | null
  readonly selection: string
  readonly expanded: string
  readonly left: DesignerLeftMode
  readonly right: DesignerRightTool
}

type ScreenItem = keyof ScreenItems

/** What a snapshot asks to bring back: its fields, with what an earlier restore had not confirmed taken over. */
interface RestoreTarget {
  readonly tabs: DesignerSessionTab[]
  readonly activeFlowId: string | null
  readonly selection: DesignerSessionSnapshot['explorer']['selection']
  readonly expandedGroupIds: string[]
  readonly leftMode: string
  readonly rightTool: string
  /** the run result watches and the results shown, armed again for the Flows it restores. */
  readonly runWatches: NonNullable<DesignerSessionSnapshot['runWatches']>
  readonly runSeen: NonNullable<DesignerSessionSnapshot['runSeen']>
}

function restoreTarget(saved: DesignerSessionSnapshot): RestoreTarget {
  const pending = saved.pending
  return {
    tabs: uniqueTabs([...saved.tabs, ...(pending?.tabs ?? [])]),
    activeFlowId: pending?.activeFlowId !== undefined ? pending.activeFlowId : saved.activeFlowId,
    selection: pending?.explorer.selection ?? saved.explorer.selection,
    expandedGroupIds: [...new Set([...saved.explorer.expandedGroupIds, ...(pending?.explorer.expandedGroupIds ?? [])])],
    leftMode: pending?.leftMode ?? saved.leftMode,
    rightTool: pending?.rightTool ?? saved.rightTool,
    runWatches: saved.runWatches ?? [],
    runSeen: saved.runSeen ?? [],
  }
}

interface RestoreRun {
  readonly seq: number
  readonly pid: string
  readonly owner: string | null
  readonly target: RestoreTarget
  /** The screen as last seen while the restore runs (the restore itself changes nothing before it ends). */
  seen: ScreenItems
  /** The items the user changed since the restore began — the user's even when changed back. */
  readonly touched: Set<ScreenItem>
  /** The Flows the user closed meanwhile (and did not open again): neither restored nor kept as pending. */
  readonly closed: Set<string>
  phase: 'reading' | 'pending'
  /** The Explorer's tree when the read failed; a newer one is the retry. */
  failedTree?: readonly GroupTreeNode[]
  /** F148-6: the snapshot came from localStorage. */
  readonly local: boolean
  /** F148-6: the other open Projects (and those of the saved tabs), in order. */
  readonly others: readonly string[]
  /** F148-6: their tree reads, once answered. */
  otherTrees?: Map<string, OtherTree>
}

/** F148-6: another Project's tree, refused (403 / 404), or a passing failure (its tabs open unchecked). */
type OtherTree = GroupTreeNode[] | 'refused' | 'failed'

/** F148-6: the restore notice of a snapshot read from localStorage. */
export interface DesignerRestoreNotice {
  readonly projects: number
  readonly tabs: number
  readonly dropped: number
  readonly active: { readonly projectId: string; readonly flowId: string; readonly name: string } | null
  /** the Flow tabs counted, and the Project names of the trees read. */
  readonly flowIds: readonly string[]
  readonly projectNames: Readonly<Record<string, string>>
}

/** F148-6: the screen items of a snapshot (no names, Groups of tabs, pending or run watches), to tell a changed screen. */
function screenKey(snapshot: DesignerSessionSnapshot): string {
  return JSON.stringify([
    snapshot.projectId,
    snapshot.projects.map((project) => [project.projectId, [...project.expandedGroupIds].sort()]),
    snapshot.explorer.selection,
    [...snapshot.explorer.expandedGroupIds].sort(),
    snapshot.tabs.map((tab) => [tab.projectId, tab.flowId]),
    snapshot.activeFlowId,
    snapshot.leftMode,
    snapshot.rightTool,
  ])
}

function uniqueTabs(tabs: readonly DesignerSessionTab[]): DesignerSessionTab[] {
  const seen = new Set<string>()
  return tabs.filter((tab) => !seen.has(tab.flowId) && !!seen.add(tab.flowId))
}

function sameSelection(a: ExplorerSelection, b: ExplorerSelection): boolean {
  return a === b || (!!a && !!b && a.kind === b.kind && a.id === b.id)
}

export function useDesignerRestore(deps: DesignerRestoreDeps) {
  const { center, layout, projectId, explorerSelection, explorerExpanded, runResult, requestExplorer, menuToast } = deps
  const projectStore = useProjectStore()
  const { t } = useI18n()

  function screenItems(): ScreenItems {
    return {
      tabs: center.state.tabs.map((tab) => tab.flowId).join('\n'),
      active: center.state.activeFlowId,
      selection: JSON.stringify(explorerSelection.value),
      expanded: [...explorerExpanded.value].sort().join('\n'),
      left: layout.activeLeftMode,
      right: layout.activeRightTool,
    }
  }

  // F148-6: the open Groups of each open Project, as last shown (the Explorer shows the active one).
  const expandedByProject = new Map<string, string[]>()
  // F148-6: the Project made active whose open Groups the Explorer has not reported yet (it starts each Project closed).
  let explorerAwait: { pid: string; groups: string[] } | null = null
  let entering = false

  watch(projectId, (id, previous) => {
    if (entering || id === null || id === previous) return
    const groups = expandedByProject.get(id) ?? []
    explorerAwait = { pid: id, groups }
    const select = projectStore.explicitOpenProjectId === id ? { kind: 'project' as const, id: projectNodeId(id) } : null
    if (groups.length > 0) requestExplorer({ select, expand: groups, reveal: false })
  }, { flush: 'sync' })
  watch(explorerExpanded, () => { explorerAwait = null }, { flush: 'sync' })

  // F148-6: the screen this tab entered with; localStorage is written from the first save that differs from it.
  let sharedBaseline: string | null = null
  let sharedChanged = false
  let sharedLatest: { owner: string | null; snapshot: DesignerSessionSnapshot } | null = null
  let sharedTimer: ReturnType<typeof setTimeout> | null = null

  // After the screen settles (the Explorer applies a request on its next update).
  function writeShared(snapshot: DesignerSessionSnapshot) {
    sharedLatest = { owner: projectStore.designerSessionOwner, snapshot }
    if (sharedTimer === null) sharedTimer = setTimeout(flushShared, 0)
  }

  function flushShared() {
    sharedTimer = null
    const latest = sharedLatest
    sharedLatest = null
    if (!latest || closing || latest.owner !== projectStore.designerSessionOwner) return
    if (!sharedChanged && screenKey(latest.snapshot) === sharedBaseline) return
    sharedChanged = true
    projectStore.writeSharedDesignerSession(latest.snapshot)
  }

  let restoreSeq = 0
  let restoring: RestoreRun | null = null
  let saving = false
  let closing = false

  // The failed tree read of a waiting restore ('' = no server message), shown by the Project Explorer with its retry.
  const restoreError = ref<string | null>(null)

  function endRestore() {
    restoreSeq += 1
    restoring = null
    restoreError.value = null
  }

  function restoreAlive(run: RestoreRun): boolean {
    return (
      !closing &&
      run === restoring &&
      run.seq === restoreSeq &&
      run.pid === projectStore.currentProjectId &&
      run.owner === projectStore.designerSessionOwner
    )
  }

  const tabIdsOf = (items: ScreenItems) => (items.tabs ? items.tabs.split('\n') : [])

  // Every change seen while a restore runs is the user's, and stays the user's per item until the restore ends.
  function noteUserChanges(run: RestoreRun) {
    const now = screenItems()
    for (const item of Object.keys(now) as ScreenItem[]) if (now[item] !== run.seen[item]) run.touched.add(item)
    const open = tabIdsOf(now)
    for (const flowId of tabIdsOf(run.seen)) if (!open.includes(flowId)) run.closed.add(flowId)
    for (const flowId of open) run.closed.delete(flowId)
    run.seen = now
  }

  function startRestore() {
    const read = projectStore.readDesignerSession()
    if (!read) return
    const saved = read.snapshot
    const current = projectStore.currentProjectId
    if (current !== null && current !== saved.projectId) return
    const openIds = saved.projects.map((project) => project.projectId)
    const others = [...new Set([...openIds, ...saved.tabs.map((tab) => tab.projectId)])].filter((id) => id !== saved.projectId)
    sharedBaseline = screenKey(saved)
    for (const id of openIds) projectStore.addOpenProject(id)
    for (const project of saved.projects) {
      if (project.projectId !== saved.projectId) expandedByProject.set(project.projectId, [...project.expandedGroupIds])
    }
    entering = true
    if (current === null) projectStore.restoreCurrentProject(saved.projectId)
    entering = false
    // Directly, before the Project watch would: its setProject would clear tabs this restore has opened by then.
    center.setProject(saved.projectId)
    restoring = {
      seq: ++restoreSeq,
      pid: saved.projectId,
      owner: projectStore.designerSessionOwner,
      target: restoreTarget(saved),
      seen: screenItems(),
      touched: new Set(),
      closed: new Set(),
      phase: 'reading',
      local: read.local,
      others,
    }
    void readRestoreTree(restoring)
  }

  const readTree = (pid: string) => projectStore.fetchGroupTree(pid, { includeTerminal: true, includeArchived: true, force: true })

  async function readOtherTrees(run: RestoreRun): Promise<Map<string, OtherTree>> {
    const trees = new Map<string, OtherTree>()
    await Promise.all(run.others.map(async (pid) => {
      try {
        trees.set(pid, await readTree(pid))
      } catch (error) {
        const { status } = projectStore.readFailureOf(error)
        trees.set(pid, status === 403 || status === 404 ? 'refused' : 'failed')
      }
    }))
    return trees
  }

  async function readRestoreTree(run: RestoreRun) {
    run.phase = 'reading'
    restoreError.value = null
    const others = run.otherTrees ? Promise.resolve(run.otherTrees) : readOtherTrees(run)
    let nodes: GroupTreeNode[] | null
    try {
      nodes = await readTree(run.pid)
    } catch (error) {
      run.otherTrees = await others
      if (!restoreAlive(run)) return
      const { status } = projectStore.readFailureOf(error)
      if (status === 403 || status === 404) nodes = null
      else {
        run.phase = 'pending'
        run.failedTree = projectStore.getCachedGroupTree(run.pid)
        restoreError.value = error instanceof Error ? error.message.trim() : ''
        return
      }
    }
    run.otherTrees = await others
    // The Explorer takes the new Project (which clears its Group context) before that context is asked for.
    await nextTick()
    if (restoreAlive(run)) applyRestore(run, nodes)
  }

  // A passing failure: the Explorer's next successful tree read (its retry / refresh) is the restore's retry.
  watch(
    () => projectStore.getCachedGroupTree(restoring?.pid ?? ''),
    (tree) => {
      const run = restoring
      if (run && run.phase === 'pending' && tree && tree !== run.failedTree && restoreAlive(run)) void readRestoreTree(run)
    },
  )


  /** The Flows of a Project's tree by id, its Group ids and its name. */
  function treeOf(pid: string, nodes: readonly GroupTreeNode[]) {
    const project = buildExplorerProject([...nodes], projectNodeId(pid))
    const groups = project?.groups ?? []
    return {
      flows: new Map(groups.flatMap((group) => group.flows.map((flow) => [flow.id, flow] as const))),
      groupIds: new Set(groups.map((group) => group.id)),
      name: project && project.name !== project.id ? project.name : null,
    }
  }

  function applyRestore(run: RestoreRun, nodes: GroupTreeNode[] | null) {
    noteUserChanges(run)
    const { target, touched, closed, pid } = run
    // Ended first, so nothing the restore changes below is taken for the user's.
    endRestore()
    // F148-6: each Project's tree (null: a passing failure, its tabs open unchecked); a refused Project is left out.
    const trees = new Map<string, ReturnType<typeof treeOf> | null>()
    const refused = new Set<string>()
    const answers: [string, OtherTree][] = [[pid, nodes ?? 'refused'], ...(run.otherTrees ?? [])]
    for (const [id, tree] of answers) {
      if (tree === 'refused') refused.add(id)
      else trees.set(id, tree === 'failed' ? null : treeOf(id, tree))
    }
    const flows = trees.get(pid)?.flows ?? new Map<string, unknown>()
    const groupIds = trees.get(pid)?.groupIds ?? new Set<string>()
    const userActive = center.state.activeFlowId
    const userLeft = layout.activeLeftMode

    // Flow tabs in their saved order, after the ones the user opened meanwhile; a Flow the user closed stays closed.
    const inTreeTab = (tab: DesignerSessionTab) => {
      const tree = trees.get(tab.projectId)
      return tree === null || !!tree?.flows.has(tab.flowId)
    }
    const kept = target.tabs.filter((tab) => !closed.has(tab.flowId))
    const tabs = kept.filter(inTreeTab)
    for (const tab of tabs) {
      if (center.state.tabs.some((open) => open.flowId === tab.flowId)) continue
      const flowName = trees.get(tab.projectId)?.flows.get(tab.flowId)?.name ?? tab.name
      center.openFlow({ projectId: tab.projectId, flowId: tab.flowId, flowName })
      graphChecks.value = [...graphChecks.value, { flowId: tab.flowId, pid: tab.projectId }]
    }
    const userTabs = touched.has('tabs') || touched.has('active')
    const savedActive = tabs.some((tab) => tab.flowId === target.activeFlowId) ? target.activeFlowId : (center.state.tabs[0]?.flowId ?? null)
    const active = userTabs && userActive !== null ? userActive : savedActive
    if (active !== null) center.activateFlow(active)
    for (const [id, tree] of trees) {
      const saved = expandedByProject.get(id)
      if (id !== pid && tree && saved) expandedByProject.set(id, saved.filter((groupId) => tree.groupIds.has(groupId)))
    }
    for (const id of refused) {
      expandedByProject.delete(id)
      if (id !== pid) projectStore.closeProject(id, center.state.tabs.map((tab) => tab.projectId))
    }
    if (refused.has(pid)) {
      projectStore.closeProject(pid, center.state.tabs.map((tab) => tab.projectId))
      menuToast(() => t('gui.designer.project_explorer.load_failed'), 'warning')
    }

    // The Group context, through the request the File menu uses (openGroup would record a recent Group). The selection
    // and the open Groups are each as saved, so a Group folded over its selected Flow stays folded.
    const selected = target.selection
    const inTree =
      selected === null || refused.has(pid)
        ? false
        : selected.kind === 'project'
          ? selected.id === projectNodeId(pid)
          : selected.kind === 'group'
            ? groupIds.has(selected.id)
            : flows.has(selected.id)
    const select = touched.has('selection') ? explorerSelection.value : inTree ? selected : null
    const expand = touched.has('expanded') ? [] : target.expandedGroupIds.filter((id) => groupIds.has(id))
    if (!refused.has(pid) && (expand.length > 0 || !sameSelection(select, explorerSelection.value))) requestExplorer({ select, expand, reveal: false })

    // The panel tabs after that request, which brings the Project Explorer to the front.
    const savedLeft = DESIGNER_LEFT_MODES.find((mode) => mode === target.leftMode)
    const savedRight = DESIGNER_RIGHT_TOOLS.find((tool) => tool === target.rightTool)
    layout.activeLeftMode = touched.has('left') ? userLeft : (savedLeft ?? userLeft)
    if (!touched.has('right') && savedRight) layout.activeRightTool = savedRight

    // the run result watches of the Flows restored here (the same Project's tree only; a Flow whose
    // Graph read is refused closes, and its watch goes with the tab) — a result shown before the F5 is not shown again.
    const restored = new Set(tabs.map((tab) => tab.flowId))
    runResult.restore(target.runWatches.filter((entry) => restored.has(entry.flowId)),
      target.runSeen.filter((entry) => restored.has(entry.flowId)))

    // The names of the trees read: the tabs and the file root show them without the project list.
    const projectNames: Record<string, string> = {}
    for (const [id, tree] of trees) if (tree?.name) projectNames[id] = tree.name
    for (const [id, name] of Object.entries(projectNames)) projectStore.rememberProjectName(id, name)
    if (run.local) {
      noticeState.value = {
        projects: projectStore.openProjectIds.length,
        tabs: center.state.tabs.length,
        dropped: kept.length - tabs.length,
        active: activeTabOf(),
        flowIds: center.state.tabs.map((tab) => tab.flowId),
        projectNames,
      }
    }

    saving = true
    save()
  }

  // F148-6: the restore notice (a snapshot read from localStorage), in the current language.
  const noticeState = ref<DesignerRestoreNotice | null>(null)
  const notice = computed(() => {
    const state = noticeState.value
    if (!state) return null
    const counts = { projects: state.projects, tabs: state.tabs }
    const active = state.active
    const project = active
      ? (state.projectNames[active.projectId] ?? projectStore.projects.find((item) => item.id === active.projectId)?.name ?? active.projectId)
      : ''
    return {
      title: t('gui.designer.shell.restore_notice.title'),
      summary: active
        ? t('gui.designer.shell.restore_notice.summary_active', { ...counts, flow: flowLabel(active.flowId) ?? active.name, project })
        : t('gui.designer.shell.restore_notice.summary', counts),
      dropped: state.dropped > 0 ? t('gui.designer.shell.restore_notice.dropped', { count: state.dropped }) : null,
    }
  })

  function activeTabOf(): DesignerRestoreNotice['active'] {
    const tab = center.state.tabs.find((open) => open.flowId === center.state.activeFlowId)
    return tab ? { projectId: tab.projectId, flowId: tab.flowId, name: tab.name } : null
  }

  // A counted tab closed by its refused Graph read is one more left out.
  function dropFromNotice(flowId: string) {
    const state = noticeState.value
    if (!state || !state.flowIds.includes(flowId)) return
    noticeState.value = {
      ...state,
      tabs: state.tabs - 1,
      dropped: state.dropped + 1,
      flowIds: state.flowIds.filter((id) => id !== flowId),
      active: state.active?.flowId === flowId ? activeTabOf() : state.active,
    }
  }

  /** The notice's [탭 모두 닫기]. */
  function closeAllTabs() {
    noticeState.value = null
    for (const tab of [...center.state.tabs]) center.closeFlow(tab.flowId)
  }

  // Restored tabs whose first Graph read has not answered yet. A refused one (403 / 404: no access any more, or removed
  // after the tree read) closes; a passing failure stays with its retry. Only while its tab is of the Project it was opened in.
  const graphChecks = ref<{ flowId: string; pid: string }[]>([])

  watch(
    () => graphChecks.value.map(({ flowId }) => center.state.graphs[flowId]?.status ?? null),
    () => {
      const waiting: { flowId: string; pid: string }[] = []
      for (const check of graphChecks.value) {
        const load = center.state.graphs[check.flowId]
        if (!load || center.state.tabs.find((tab) => tab.flowId === check.flowId)?.projectId !== check.pid) continue
        if (load.status === 'loading') waiting.push(check)
        else if (load.status === 'error' && (load.httpStatus === 403 || load.httpStatus === 404)) {
          center.closeFlow(check.flowId)
          dropFromNotice(check.flowId)
        }
      }
      if (waiting.length !== graphChecks.value.length) graphChecks.value = waiting
    },
  )

  // Another Project, or none (Project Close): a waiting restore ends there, and what is shown from then on is saved.
  watch(projectId, (id) => {
    if (!restoring || restoring.pid === id) return
    endRestore()
    saving = true
    save()
  })

  // A logout (or another user) ends a waiting restore; nothing is kept while nobody is signed in.
  watch(
    () => projectStore.designerSessionOwner,
    () => {
      if (restoring) endRestore()
    },
  )

  /** The Group of each Flow, from the trees of the Project read so far. */
  function flowGroupIds(pid: string): Map<string, string> {
    const ids = new Map<string, string>()
    for (const includeTerminal of [true, false]) {
      const nodes = projectStore.getCachedGroupTree(pid, includeTerminal)
      for (const group of (nodes && buildExplorerProject(nodes, projectNodeId(pid))?.groups) || []) {
        for (const flow of group.flows) ids.set(flow.id, group.id)
      }
    }
    return ids
  }

  function save() {
    if (!saving || closing) return
    const pid = projectId.value
    if (pid === null) {
      sharedLatest = null
      projectStore.clearDesignerSession()
      return
    }
    const groupOf = new Map<string, Map<string, string>>()
    const groupIdOf = (tab: { projectId: string; flowId: string }) => {
      if (!groupOf.has(tab.projectId)) groupOf.set(tab.projectId, flowGroupIds(tab.projectId))
      return groupOf.get(tab.projectId)!.get(tab.flowId) ?? null
    }
    const selection = explorerSelection.value
    const expanded = explorerAwait?.pid === pid ? [...explorerAwait.groups] : [...explorerExpanded.value]
    expandedByProject.set(pid, expanded)
    const openIds = [...new Set([...projectStore.openProjectIds, pid])]
    for (const id of [...expandedByProject.keys()]) if (!openIds.includes(id)) expandedByProject.delete(id)
    const snapshot: DesignerSessionSnapshot = {
      v: 2,
      projectId: pid,
      projects: openIds.map((id) => ({ projectId: id, expandedGroupIds: [...(expandedByProject.get(id) ?? [])] })),
      explorer: { selection: selection ? { kind: selection.kind, id: selection.id } : null, expandedGroupIds: [...expanded] },
      tabs: center.state.tabs.map((tab) => ({ projectId: tab.projectId, flowId: tab.flowId, name: tab.name, groupId: groupIdOf(tab) })),
      activeFlowId: center.state.activeFlowId,
      leftMode: layout.activeLeftMode,
      rightTool: layout.activeRightTool,
    }
    // the run result watches of the open Flows and the results shown in them (only when any); a
    // restore still waiting keeps the saved ones of the Flows it has not brought back yet.
    const open = new Set(snapshot.tabs.map((tab) => tab.flowId))
    const results = runResult.persisted()
    let runWatches = results.watches.filter((entry) => open.has(entry.flowId))
    let runSeen = results.seen.filter((entry) => open.has(entry.flowId))
    if (restoring && restoring.pid === pid) {
      runWatches = [...runWatches, ...restoring.target.runWatches.filter((entry) => !runWatches.some((w) => w.flowId === entry.flowId))]
      runSeen = [...runSeen, ...restoring.target.runSeen.filter((entry) => !runSeen.some((w) => w.flowId === entry.flowId))]
    }
    if (runWatches.length > 0) snapshot.runWatches = runWatches.map((entry) => ({ ...entry }))
    if (runSeen.length > 0) snapshot.runSeen = runSeen.map((entry) => ({ flowId: entry.flowId, keys: [...entry.keys] }))
    // A restore still waiting: what it has not confirmed stays for the next entry, except what the user changed.
    const run = restoring
    if (run && run.pid === pid) {
      noteUserChanges(run)
      const { target, touched, closed } = run
      const pending: NonNullable<DesignerSessionSnapshot['pending']> = {
        tabs: target.tabs.filter((tab) => !closed.has(tab.flowId)),
        explorer: {
          selection: touched.has('selection') ? null : target.selection,
          expandedGroupIds: touched.has('expanded') ? [] : target.expandedGroupIds,
        },
      }
      if (!touched.has('tabs') && !touched.has('active')) pending.activeFlowId = target.activeFlowId
      if (!touched.has('left')) pending.leftMode = target.leftMode
      if (!touched.has('right')) pending.rightTool = target.rightTool
      snapshot.pending = pending
    }
    projectStore.writeDesignerSession(snapshot, false)
    writeShared(snapshot)
  }

  // Every change of a restorable item (tab names included) is saved; while a restore waits, only from the user's first
  // change on.
  watch(
    () => JSON.stringify([projectId.value, projectStore.openProjectIds, screenItems(), center.state.tabs.map((tab) => tab.name), runResult.persisted()]),
    () => {
      const run = restoring
      if (run && run.pid === projectId.value) {
        noteUserChanges(run)
        if (!saving && run.touched.size === 0) return
        saving = true
      }
      save()
    },
  )

  return {
    restoreError,
    endRestore,
    notice,
    closeAllTabs,
    /** Entry: the F5 restore, else the screen is saved from here on. */
    begin() {
      startRestore()
      if (!restoring) {
        saving = true
        save()
      }
    },
    /** Designer 닫기: an explicit close is not an F5 — neither a waiting restore nor a later change writes the snapshot again. */
    close() {
      endRestore()
      closing = true
      sharedLatest = null
    },
  }
}
