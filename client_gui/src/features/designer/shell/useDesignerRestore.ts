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
//   · What the user changed while it waited stays, even when changed back: an item the user touched (the tabs, the
//     active Flow, the Explorer selection / open Groups, a panel tab) is the user's until the restore ends, a Flow the
//     user closed is not opened again, and restored tabs go after the tabs the user opened.
//   · Saving starts when the restore ends, or at the user's first change while it waits; the saved items it has not
//     confirmed and the user has not changed are kept as `pending`, so the entry state never replaces them.
import { nextTick, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { createRunResultWatch } from '@/features/ai'
import { useProjectStore, type DesignerSessionSnapshot, type DesignerSessionTab, type GroupTreeNode } from '@/features/project'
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
  /** True when the restore made the Project current (a refused tree takes it back). */
  readonly setProject: boolean
  /** The screen as last seen while the restore runs (the restore itself changes nothing before it ends). */
  seen: ScreenItems
  /** The items the user changed since the restore began — the user's even when changed back. */
  readonly touched: Set<ScreenItem>
  /** The Flows the user closed meanwhile (and did not open again): neither restored nor kept as pending. */
  readonly closed: Set<string>
  phase: 'reading' | 'pending'
  /** The Explorer's tree when the read failed; a newer one is the retry. */
  failedTree?: readonly GroupTreeNode[]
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
    const saved = projectStore.readDesignerSession()
    const current = projectStore.currentProjectId
    if (!saved || (current !== null && current !== saved.projectId)) return
    if (current === null) projectStore.restoreCurrentProject(saved.projectId)
    // Directly, before the Project watch would: its setProject would clear tabs this restore has opened by then.
    center.setProject(saved.projectId)
    restoring = {
      seq: ++restoreSeq,
      pid: saved.projectId,
      owner: projectStore.designerSessionOwner,
      target: restoreTarget(saved),
      setProject: current === null,
      seen: screenItems(),
      touched: new Set(),
      closed: new Set(),
      phase: 'reading',
    }
    void readRestoreTree(restoring)
  }

  async function readRestoreTree(run: RestoreRun) {
    run.phase = 'reading'
    restoreError.value = null
    let nodes: GroupTreeNode[]
    try {
      nodes = await projectStore.fetchGroupTree(run.pid, { includeTerminal: true, includeArchived: true, force: true })
    } catch (error) {
      if (!restoreAlive(run)) return
      const { status } = projectStore.readFailureOf(error)
      if (status === 403 || status === 404) refuseRestore(run)
      else {
        run.phase = 'pending'
        run.failedTree = projectStore.getCachedGroupTree(run.pid)
        restoreError.value = error instanceof Error ? error.message.trim() : ''
      }
      return
    }
    // The Explorer takes the new Project (which clears its Group context) before that context is asked for.
    await nextTick()
    if (restoreAlive(run)) applyRestore(run, nodes)
  }

  // The Project itself is refused: its snapshot goes, and the Project this restore set with it.
  function refuseRestore(run: RestoreRun) {
    endRestore()
    saving = true
    projectStore.clearDesignerSession()
    if (!run.setProject) return
    projectStore.closeCurrentProject()
    menuToast(() => t('gui.designer.project_explorer.load_failed'), 'warning')
  }

  // A passing failure: the Explorer's next successful tree read (its retry / refresh) is the restore's retry.
  watch(
    () => projectStore.getCachedGroupTree(restoring?.pid ?? ''),
    (tree) => {
      const run = restoring
      if (run && run.phase === 'pending' && tree && tree !== run.failedTree && restoreAlive(run)) void readRestoreTree(run)
    },
  )


  function applyRestore(run: RestoreRun, nodes: GroupTreeNode[]) {
    noteUserChanges(run)
    const { target, touched, closed, pid } = run
    // Ended first, so nothing the restore changes below is taken for the user's.
    endRestore()
    const groups = buildExplorerProject(nodes, projectNodeId(pid))?.groups ?? []
    const flows = new Map(groups.flatMap((group) => group.flows.map((flow) => [flow.id, flow] as const)))
    const groupIds = new Set(groups.map((group) => group.id))
    const userActive = center.state.activeFlowId
    const userLeft = layout.activeLeftMode

    // Flow tabs in their saved order, after the ones the user opened meanwhile; a Flow the user closed stays closed.
    const tabs = target.tabs.filter((tab) => flows.has(tab.flowId) && !closed.has(tab.flowId))
    for (const tab of tabs) {
      if (center.state.tabs.some((open) => open.flowId === tab.flowId)) continue
      center.openFlow({ projectId: pid, flowId: tab.flowId, flowName: flows.get(tab.flowId)!.name })
      graphChecks.value = [...graphChecks.value, { flowId: tab.flowId, pid }]
    }
    const userTabs = touched.has('tabs') || touched.has('active')
    const savedActive = tabs.some((tab) => tab.flowId === target.activeFlowId) ? target.activeFlowId : (center.state.tabs[0]?.flowId ?? null)
    const active = userTabs && userActive !== null ? userActive : savedActive
    if (active !== null) center.activateFlow(active)

    // The Group context, through the request the File menu uses (openGroup would record a recent Group). The selection
    // and the open Groups are each as saved, so a Group folded over its selected Flow stays folded.
    const selected = target.selection
    const inTree =
      selected === null
        ? false
        : selected.kind === 'project'
          ? selected.id === projectNodeId(pid)
          : selected.kind === 'group'
            ? groupIds.has(selected.id)
            : flows.has(selected.id)
    const select = touched.has('selection') ? explorerSelection.value : inTree ? selected : null
    const expand = touched.has('expanded') ? [] : target.expandedGroupIds.filter((id) => groupIds.has(id))
    if (expand.length > 0 || !sameSelection(select, explorerSelection.value)) requestExplorer({ select, expand, reveal: false })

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

    saving = true
    save()
  }

  // Restored tabs whose first Graph read has not answered yet. A refused one (403 / 404: no access any more, or removed
  // after the tree read) closes; a passing failure stays with its retry. Only for the Project it was opened in.
  const graphChecks = ref<{ flowId: string; pid: string }[]>([])

  watch(
    () => graphChecks.value.map(({ flowId }) => center.state.graphs[flowId]?.status ?? null),
    () => {
      const waiting: { flowId: string; pid: string }[] = []
      for (const check of graphChecks.value) {
        const load = center.state.graphs[check.flowId]
        if (!load || center.state.projectId !== check.pid) continue
        if (load.status === 'loading') waiting.push(check)
        else if (load.status === 'error' && (load.httpStatus === 403 || load.httpStatus === 404)) center.closeFlow(check.flowId)
      }
      if (waiting.length !== graphChecks.value.length) graphChecks.value = waiting
    },
  )

  // Another Project, or none (Project Close): a waiting restore ends there, and what is shown from then on is saved.
  watch(projectId, (id) => {
    graphChecks.value = graphChecks.value.filter((check) => check.pid === id)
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
      projectStore.clearDesignerSession()
      return
    }
    const groupOf = flowGroupIds(pid)
    const selection = explorerSelection.value
    const snapshot: DesignerSessionSnapshot = {
      v: 1,
      projectId: pid,
      explorer: { selection: selection ? { kind: selection.kind, id: selection.id } : null, expandedGroupIds: [...explorerExpanded.value] },
      tabs: center.state.tabs.map((tab) => ({ flowId: tab.flowId, name: tab.name, groupId: groupOf.get(tab.flowId) ?? null })),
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
    projectStore.writeDesignerSession(snapshot)
  }

  // Every change of a restorable item (tab names included) is saved; while a restore waits, only from the user's first
  // change on.
  watch(
    () => JSON.stringify([projectId.value, screenItems(), center.state.tabs.map((tab) => tab.name), runResult.persisted()]),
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
    },
  }
}
