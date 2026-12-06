// The Designer File menu. Every item reaches the product function that
// already exists, nothing is a separate behaviour of the menu:
//   · New Project / Project Open… / Recent Project — the Project Dialog and its "열기" (0040): the store
//     opens the Dialog (with the create child for New Project) or opens the recent Project the way
//     "열기" does; the Explorer selects the opened Project through the same explicit-open signal.
//   · Project Close — the store clears the current Project; Explorers and Center follow (0042).
//   F150 작업 C: the four Group / Flow dialogs below have a 「프로젝트」 field (dialogProject) and act on that Project.
//   · New Group / Group Open… / Recent Group — the Group is selected and opened (its Flow list unfolded)
//     in the Project Explorer; a new Group is created through the store and the tree re-read.
//   · Group Close — the Group chosen in the Explorer is folded and the selection cleared. The
//     Explorer selection is listened to for this alone; it still does not activate anything.
//   · New Flow / Flow Open… / Recent Flow — the same opening as the Explorer's double click (select +
//     open in the Center); a new Flow is created through the store and the tree re-read.
//   · Flow Close — closes the active Flow tab, as the tab's own close does.
//   · Designer 닫기 — this Shell is router-free; it emits `close-designer` and the App Shell
//     moves to the Dashboard.
// Availability follows each command's precondition (designerTop.ts DesignerMenuTargets). Recent
// Project / Group / Flow entries are recorded in the store when a Project is opened and when
// this Shell opens a Group or Flow; the Group / Flow lists show the current Project's entries.
import { computed, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useProjectStore, type CreatedGroup, type FlowRef } from '@/features/project'
import type { CanvasNodeSpec, DesignerCenterSession } from '../center/designerCenterSession'
import type { DesignerCreatedFlow } from '../fileMenu/DesignerFlowCreateDialog.vue'
import {
  buildExplorerProject,
  projectNodeId,
  type ExplorerFlow,
  type ExplorerGroup,
  type ExplorerRootRefresh,
  type ExplorerSelection,
  type ExplorerStateRequest,
  type ProjectExplorerFlowEvent,
} from '@/features/project/explorer/projectExplorerTree'
import type { DesignerRecentLists, DesignerRecentRequest } from '../top/designerTop'
import type { DesignerLayoutState } from './designerLayout'

export type FileMenuDialog = 'group-open' | 'flow-open' | 'group-new' | 'flow-new' | null

export interface DesignerFileMenuDeps {
  readonly center: DesignerCenterSession
  readonly layout: DesignerLayoutState
  readonly projectId: ComputedRef<string | null>
  readonly activeFlowRef: ComputedRef<FlowRef | null>
  /** The Project Explorer's current selection (Group Close, the default Group of New Flow). Not a work target. */
  readonly explorerSelection: Ref<ExplorerSelection>
  readonly dialog: Ref<FileMenuDialog>
  /** Bumped after a Group / Flow was created so the Explorer re-reads the tree it shows. */
  readonly explorerRefreshToken: Ref<number>
}

export function useDesignerFileMenu(deps: DesignerFileMenuDeps) {
  const { center, layout, projectId, activeFlowRef, explorerSelection, dialog, explorerRefreshToken } = deps
  const projectStore = useProjectStore()
  const { t } = useI18n()

  // The recent lists the Menu Bar shows: every opened Project; the Groups / Flows of the active tab's Project only.
  const recent = computed<DesignerRecentLists>(() => {
    const pid = projectId.value
    return {
      project: projectStore.recentProjects.map(({ id, name }) => ({ id, name })),
      group: pid ? projectStore.recentGroups.filter((g) => g.projectId === pid).map(({ id, name }) => ({ id, name })) : [],
      flow: pid ? projectStore.recentFlows.filter((f) => f.projectId === pid).map(({ id, name }) => ({ id, name })) : [],
    }
  })

  // What the Shell asks the Project Explorer to show; each request is applied once (seq).
  const explorerRequest = ref<ExplorerStateRequest | null>(null)
  let explorerRequestSeq = 0

  function requestExplorer(request: Omit<ExplorerStateRequest, 'seq'>) {
    explorerRequest.value = { ...request, seq: ++explorerRequestSeq }
    // The result is in the Project Explorer: bring that Explorer to the front of the left Dock.
    layout.activeLeftMode = 'project'
  }

  // F150-2: a menu changed Project `pid`. `explorerRefreshToken` re-reads the active tab's root as before; another
  // Project's root is asked by name (refreshExplorerRoot). A folded root reads when it is opened.
  const explorerRootRefresh = ref<ExplorerRootRefresh | null>(null)
  let explorerRootRefreshSeq = 0

  /** `tokenRoot`: the root the last token bump re-read (the active tab's Project at that moment). */
  function refreshExplorerRoot(pid: string | null, tokenRoot: string | null = projectId.value) {
    if (pid && pid !== tokenRoot) explorerRootRefresh.value = { seq: ++explorerRootRefreshSeq, projectId: pid }
  }

  function refreshExplorerFor(pid: string | null) {
    explorerRefreshToken.value += 1
    refreshExplorerRoot(pid)
  }

  // The display tree of the current Project as the Explorer derives it, from the store's cache
  // (the Explorer has read it by the time a Group / Flow can be opened). Null before that.
  function explorerProject(pid: string) {
    const nodes = projectStore.getCachedGroupTree(pid)
    return nodes ? buildExplorerProject(nodes, projectNodeId(pid)) : null
  }

  // The Group's display name for the recent list. `known` is the name the caller already holds
  // (the create dialog's Group select); otherwise the cached tree, and when that cache is empty
  // (a create has just invalidated it, or the tree is not read yet) the name recorded before,
  // so a recent entry is never overwritten with the raw `module:<project>:<key>` id.
  function groupNameOf(pid: string, groupId: string, known?: string): string {
    if (known) return known
    return (
      explorerProject(pid)?.groups.find((group) => group.id === groupId)?.name ??
      projectStore.recentGroups.find((group) => group.id === groupId && group.projectId === pid)?.name ??
      groupId
    )
  }

  // F150 작업 C: the Project the four File menu dialogs are on — set when one opens (the target Project rule),
  // changed by their 「프로젝트」 field; their result is created / opened in it. Null = the active tab's.
  const dialogProject = ref<string | null>(null)
  const dialogProjectId = (): string | null => dialogProject.value ?? projectId.value

  function openFileDialog(kind: Exclude<FileMenuDialog, null>, pid: string | null) {
    dialogProject.value = pid
    dialog.value = kind
  }

  // Default Group for New Flow, in the dialog's Project: the Group chosen in the Explorer, else the active Flow's Group.
  const flowCreateGroupId = computed<string | null>(() => {
    const pid = dialogProjectId()
    if (!pid) return null
    const selected = explorerSelection.value
    if (selected?.kind === 'group') return explorerGroup(pid, selected.id) ? selected.id : null
    const flowId = activeFlowRef.value?.groupId ?? null
    if (flowId === null || center.activeProjectId.value !== pid) return null
    return explorerProject(pid)?.groups.find((group) => group.flows.some((flow) => flow.id === flowId))?.id ?? null
  })

  // Every way of opening a Flow ends here — the Explorer's double click / Enter (`reveal` false:
  // the Explorer already shows that selection), Flow Open…, Recent Flow and a new Flow (`groupName`:
  // the name the create dialog showed, since the tree cache is being re-read at that moment). F148-3: a Flow of any
  // Project opens as one more tab.
  function openFlow(payload: ProjectExplorerFlowEvent, reveal: boolean, groupName?: string, seedNode?: CanvasNodeSpec) {
    center.openFlow(payload, seedNode ? { seedNode } : undefined)
    projectStore.recordRecentFlow({ id: payload.flowId, name: payload.flowName, projectId: payload.projectId, groupId: payload.groupId })
    projectStore.recordRecentGroup({ id: payload.groupId, name: groupNameOf(payload.projectId, payload.groupId, groupName), projectId: payload.projectId })
    if (reveal) requestExplorer({ select: { kind: 'flow', id: payload.flowId }, expand: [payload.groupId], projectId: payload.projectId })
  }

  function onActivateFlow(payload: ProjectExplorerFlowEvent) {
    openFlow(payload, false)
  }

  // Opening a Group: it is selected in the Project Explorer and its Flow list unfolded.
  function openGroup(group: { id: string; name: string }, pid: string) {
    projectStore.recordRecentGroup({ id: group.id, name: group.name, projectId: pid })
    requestExplorer({ select: { kind: 'group', id: group.id }, expand: [group.id], projectId: pid })
  }

  function onGroupChosen(group: ExplorerGroup) {
    const pid = dialogProjectId()
    dialog.value = null
    if (pid) openGroup(group, pid)
  }

  function onFlowChosen(flow: ExplorerFlow) {
    const pid = dialogProjectId()
    dialog.value = null
    if (pid) openFlow({ projectId: pid, groupId: flow.groupId, flowId: flow.id, flowName: flow.name }, true)
  }

  function onGroupCreated(created: CreatedGroup) {
    const pid = dialogProjectId()
    dialog.value = null
    if (!pid) return
    refreshExplorerFor(pid)
    openGroup({ id: created.id, name: created.title }, pid)
  }

  function onFlowCreated(created: DesignerCreatedFlow) {
    // The dialog's Project; the new tab makes it the active one (F148-2).
    const pid = dialogProjectId()
    dialog.value = null
    if (!pid) return
    refreshExplorerFor(pid)
    openFlow(
      { projectId: pid, groupId: created.groupId, flowId: created.id, flowName: created.title },
      true,
      created.groupName,
      defaultFlowNode(),
    )
  }

  // flowgate.v02.0045 T0019: a new Flow starts with one 요구사항 node on its Canvas (a document node of
  // the root type R, L0009 §2.5.1), added to its Graph draft by the Center session.
  function defaultFlowNode(): CanvasNodeSpec {
    return {
      nodeType: 'document',
      docType: 'R',
      paletteItemId: null,
      label: t('gui.designer.center.node_kinds.requirement'),
      kind: 'requirement',
    }
  }

  // flowgate.v02.0060 T#2: the Group a context menu's 새 플로우 named, for that dialog only (null = the default above).
  const flowCreateGroup = ref<string | null>(null)
  watch(dialog, (next) => {
    if (next !== 'flow-new') flowCreateGroup.value = null
    if (next === null) dialogProject.value = null
  })

  /** The 「프로젝트」 field: the lists follow the new Project; a Group named for the old one is dropped. */
  function onDialogProject(pid: string) {
    if (pid === dialogProjectId()) return
    dialogProject.value = pid
    flowCreateGroup.value = null
  }

  function onOpenRecent(request: DesignerRecentRequest) {
    if (request.kind === 'project') {
      const entry = projectStore.recentProjects.find((p) => p.id === request.id)
      if (entry) projectStore.openRecentProject(entry)
      return
    }
    const pid = projectId.value
    if (!pid) return
    if (request.kind === 'group') {
      const entry = projectStore.recentGroups.find((g) => g.id === request.id && g.projectId === pid)
      if (entry) openGroup(entry, pid)
      return
    }
    const entry = projectStore.recentFlows.find((f) => f.id === request.id && f.projectId === pid)
    if (entry) openFlow({ projectId: pid, groupId: entry.groupId, flowId: entry.id, flowName: entry.name }, true)
  }

  function explorerGroup(pid: string, groupId: string) {
    const shown = explorerProject(pid)?.groups.find((group) => group.id === groupId)
    if (shown) return shown
    // v02gui.0027: an archived Group is only in the "아카이브 포함" tree the Explorer may be showing.
    const withArchived = projectStore.getCachedGroupTree(pid, false, true)
    return (withArchived ? buildExplorerProject(withArchived, projectNodeId(pid))?.groups.find((group) => group.id === groupId) : null) ?? null
  }

  /**
   * v02gui.0012: Flows whose id changed with a Group identifier change. Each open tab closes under its old id (that id
   * no longer exists on the server) and opens under the new one with the same name, in the same order; the tab that
   * was active stays active.
   */
  function followRenamedFlowTabs(pid: string, renamed: Record<string, string>) {
    const moved = center.state.tabs.filter((tab) => tab.projectId === pid && renamed[tab.flowId])
    if (!moved.length) return
    const active = center.state.activeFlowId
    for (const tab of moved) {
      center.closeFlow(tab.flowId)
      center.openFlow({ projectId: pid, flowId: renamed[tab.flowId], flowName: tab.name })
    }
    const nextActive = active !== null ? (renamed[active] ?? active) : null
    if (nextActive !== null && center.state.tabs.some((tab) => tab.flowId === nextActive)) center.activateFlow(nextActive)
  }

  /**
   * A renamed Flow's open tab takes the new name in place; the active tab stays the active one.
   * F150: not through the Center's open path any more. That path made the tab active for a moment, so the active
   * Project went to the tab's Project and back; the Designer's Project watch (useDesignerRestore) took each change and
   * sent the Explorer a request without a selection. Every tree read of a Project with open tabs (opening its folded
   * root, another session's change) so dropped the Explorer selection, and the File menu fell back to the active tab.
   */
  function renameFlowTab(pid: string, flowId: string, name: string) {
    if (!center.state.tabs.some((tab) => tab.flowId === flowId && tab.projectId === pid)) return
    center.renameFlow(flowId, name)
  }

  /** v02gui.0027: the Group's module key — the Explorer's, else from its tree node id (`module:{project}:{key}`). */
  function groupModuleName(pid: string, groupId: string): string | null {
    const known = explorerGroup(pid, groupId)?.moduleName
    if (known) return known
    const prefix = `module:${pid}:`
    return groupId.startsWith(prefix) && groupId.length > prefix.length ? groupId.slice(prefix.length) : null
  }

  return {
    recent,
    explorerRequest,
    explorerRootRefresh,
    refreshExplorerRoot,
    refreshExplorerFor,
    requestExplorer,
    explorerProject,
    flowCreateGroupId,
    flowCreateGroup,
    dialogProject,
    openFileDialog,
    onDialogProject,
    onActivateFlow,
    onGroupChosen,
    onFlowChosen,
    onGroupCreated,
    onFlowCreated,
    onOpenRecent,
    explorerGroup,
    groupModuleName,
    followRenamedFlowTabs,
    renameFlowTab,
  }
}
