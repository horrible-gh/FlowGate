// Display archive of the open Flow: the toolbar and the clicked-row menu share this action. The server rechecks under
// its Flow guard.
import { computed, onBeforeUnmount, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useProjectStore, type FlowArchiveState } from '@/features/project'
import { foldedProjectRoots } from '@/features/project/explorer/foldedProjectRoots'
import { flowArchiveReason } from '../archive/flowArchiveReason'
import type { DesignerCenterSession } from '../center/designerCenterSession'
import { runPhaseOf, type DesignerRunPhase } from '../top/designerTop'

export interface FlowArchiveDeps {
  readonly center: DesignerCenterSession
  readonly projectId: ComputedRef<string | null>
  /** The open Flow's run phase as the run buttons show it. */
  readonly runPhase: ComputedRef<DesignerRunPhase>
  /** Bumped so the Project Explorer re-reads its tree. */
  readonly explorerRefreshToken: Ref<number>
  /** F150-2: the Project Explorer re-reads that Project's root when it is not the active tab's. */
  refreshExplorerRoot(pid: string, tokenRoot: string | null): void
  menuToast(message: string | (() => string), tone: 'success' | 'warning' | 'danger'): void
  renameFlowTab(pid: string, flowId: string, name: string): void
}

export function useFlowArchive(deps: FlowArchiveDeps) {
  const { center, projectId, runPhase, explorerRefreshToken, refreshExplorerRoot, menuToast, renameFlowTab } = deps
  const projectStore = useProjectStore()
  const { t, te } = useI18n()
  const archiveState = ref<FlowArchiveState | null>(null)
  let archiveReadSeq = 0
  // The Flow `archiveState` was read for: the same Flow keeps its last answer while it is read again.
  let archiveStateFlowId: string | null = null
  // v02test.0083: only a Flow actually running (or stopping) keeps the toolbar's Archive off on the client; a paused,
  // stopped or never-run Flow follows the server's `eligible` alone.
  function archiveRunActiveFor(flowId: string): boolean {
    const phase = center.state.activeFlowId === flowId
      ? runPhase.value : runPhaseOf(center.runStatus(flowId).run?.status)
    return phase === 'running' || phase === 'stopping' || center.state.runs[flowId]?.action === 'stop'
  }
  const archiveRunActive = computed(() => {
    const flowId = center.state.activeFlowId
    return flowId !== null && archiveRunActiveFor(flowId)
  })
  // F83-5: the same text the project tree's right-click Archive item shows (one shared rule).
  const archiveReason = computed(() => flowArchiveReason(archiveState.value, archiveRunActive.value, t, te))
  async function refreshArchiveState() {
    const flowId = center.state.activeFlowId
    const seq = ++archiveReadSeq
    if (flowId !== archiveStateFlowId) archiveState.value = null
    archiveStateFlowId = flowId
    if (!flowId) return
    try {
      const state = await projectStore.readFlowArchive(flowId)
      if (seq === archiveReadSeq && center.state.activeFlowId === flowId) archiveState.value = state
    } catch {
      // Fail closed; a run change, tree event or reopening retries.
      if (seq === archiveReadSeq) archiveState.value = null
    }
  }
  watch(() => [center.state.activeFlowId, center.activeRunStatus.value.run?.runId,
    center.activeRunStatus.value.run?.status, center.activeRunStatus.value.run?.idleReason,
    center.activeRunStatus.value.run?.lastEventSeq], () => { void refreshArchiveState() }, { immediate: true })

  // F150-2: `pid` is the Flow's own Project (the row menu's); the toolbar's active Flow defaults to the active tab's.
  async function changeArchive(flowId: string, archived: boolean, pid: string | null = projectId.value) {
    if (!pid || projectStore.archiveBusy[flowId]) return
    try {
      if (archived && archiveRunActiveFor(flowId)) return
      const result = await projectStore.setFlowArchived(pid, flowId, archived)
      // F148-3: the Flow's tab follows the answer while it is open in its Project, whichever Project is active now.
      if (center.state.tabs.some((tab) => tab.projectId === pid && tab.flowId === flowId)) center.setFlowArchived(flowId, result.archived)
      // Supersede any tree read started before this change; it must not unlock the archived Flow.
      // The token bumped in refreshArchiveTree re-reads only the active tab's root; the Flow's own root reads again too.
      const tokenRoot = projectId.value
      await refreshArchiveTree(pid)
      refreshExplorerRoot(pid, tokenRoot)
    } catch {
      menuToast(() => t('gui.designer.archive.failed'), 'warning')
      void refreshArchiveState()
    }
  }
  // v02test.0083: a Flow that is not completed (`completed === false`, or absent) is archived only after one confirmation.
  const archiveConfirmFlowId = ref<string | null>(null)
  let archiveConfirmProjectId: string | null = null
  async function archiveCompleted(flowId: string): Promise<boolean> {
    if (center.state.activeFlowId === flowId && archiveState.value) return archiveState.value.completed
    return (await projectStore.readFlowArchive(flowId)).completed
  }
  async function archiveFlow(flowId: string, pid: string | null = projectId.value) {
    if (archiveRunActiveFor(flowId)) return
    let completed: boolean
    try { completed = await archiveCompleted(flowId) } catch {
      menuToast(() => t('gui.designer.archive.failed'), 'warning')
      return
    }
    if (completed) await changeArchive(flowId, true, pid)
    else {
      archiveConfirmProjectId = pid
      archiveConfirmFlowId.value = flowId
    }
  }
  function confirmArchive() {
    const flowId = archiveConfirmFlowId.value
    const pid = archiveConfirmProjectId
    archiveConfirmFlowId.value = null
    archiveConfirmProjectId = null
    if (flowId) void changeArchive(flowId, true, pid)
  }
  function archiveActiveFlow() {
    const flowId = center.state.activeFlowId
    if (flowId && archiveState.value?.eligible && !archiveRunActive.value) void archiveFlow(flowId)
  }

  // F150-5: one subscription per open Project (not only the active tab's).
  const archiveEvents = new Map<string, () => void>()
  // F148-3: the latest tree read per Project. A read of one Project is not superseded by a tab switch or by another
  // Project's read: its answer still unlocks (or closes) that Project's open tabs while another Project is active.
  const archiveTreeSeqs = new Map<string, number>()
  let archiveDisposed = false
  async function refreshArchiveTree(pid: string, notifyExplorer = true) {
    const seq = (archiveTreeSeqs.get(pid) ?? 0) + 1
    archiveTreeSeqs.set(pid, seq)
    projectStore.invalidateGroupTree(pid)
    // F148-5: a folded root's tree is not read; it is read when the root opens again.
    if (foldedProjectRoots.has(pid)) {
      void refreshArchiveState()
      return
    }
    // F148-3: only this Project's tabs; tabs of other Projects stay as they are. They keep their last answer until the
    // tree answers (the server refuses writes to an archived Flow); a failed read locks them.
    const ownTabs = () => center.state.tabs.filter((tab) => tab.projectId === pid)
    if (notifyExplorer) explorerRefreshToken.value += 1
    try {
      const nodes = await projectStore.fetchGroupTree(pid, { includeTerminal: true, includeArchived: true, force: true })
      if (archiveDisposed || archiveTreeSeqs.get(pid) !== seq) return
      const flows = new Map(nodes.filter((n) => n.kind === 'group').map((n) => [n.id, n]))
      for (const tab of ownTabs()) {
        const flow = flows.get(tab.flowId)
        // F150: a Flow deleted in another session stays in this read as a discarded node; its tab closes as if missing.
        if (flow && !flow.discarded) {
          center.setFlowArchived(tab.flowId, !!flow.archivedAt)
          renameFlowTab(pid, tab.flowId, flow.title || flow.label)
        }
        else {
          center.closeFlow(tab.flowId)
          projectStore.forgetRecentFlow(tab.flowId)
        }
      }
    } catch {
      // A failed read cannot remove tabs or recent entries; it locks them until a read answers.
      if (!archiveDisposed && archiveTreeSeqs.get(pid) === seq) for (const tab of ownTabs()) center.setFlowArchived(tab.flowId, null)
    }
    void refreshArchiveState()
  }
  // F148-5: no subscription while the Project's root is folded; opening it reads the tree once (the Explorer reads its own).
  // F150-5: every open Project is followed; a closed Project or folded root drops its subscription.
  const openIds = computed(() => [...new Set([...projectStore.openProjectIds, ...(projectId.value ? [projectId.value] : [])])])
  watch([() => openIds.value.join('\n'), () => openIds.value.filter((pid) => !foldedProjectRoots.has(pid)).join('\n')],
    ([, liveKey], prev) => {
      const live = liveKey ? liveKey.split('\n') : []
      const wasOpen = prev?.[0]?.split('\n') ?? []
      for (const [pid, stop] of [...archiveEvents]) {
        if (live.includes(pid)) continue
        stop()
        archiveEvents.delete(pid)
      }
      for (const pid of live) {
        if (archiveEvents.has(pid)) continue
        // Open before but not followed: its root was folded and is open again.
        const reopened = wasOpen.includes(pid)
        if (reopened || projectStore.recentFlows.some((flow) => flow.projectId === pid)) void refreshArchiveTree(pid, !reopened)
        archiveEvents.set(pid, projectStore.subscribeProjectEvents(pid, {
          events: ['group_view_refresh'],
          event: () => { void refreshArchiveTree(pid) },
          resync: () => { void refreshArchiveTree(pid) },
        }))
      }
    }, { immediate: true })
  onBeforeUnmount(() => {
    for (const stop of archiveEvents.values()) stop()
    archiveEvents.clear()
    archiveReadSeq += 1
    archiveDisposed = true
  })

  return {
    archiveState,
    archiveRunActive,
    archiveRunActiveFor,
    archiveReason,
    archiveConfirmFlowId,
    changeArchive,
    archiveFlow,
    confirmArchive,
    archiveActiveFlow,
  }
}
