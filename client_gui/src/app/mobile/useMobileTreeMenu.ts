// The ⋯ menu of a Project, Group or Flow on the mobile screen: the Designer's own project tree menu (projectTreeMenu)
// drawn as sheet items, and its windows. The one mobile file that reaches the Designer's contextMenu folder.
import { computed, defineAsyncComponent, ref, shallowRef, watch } from 'vue'
import { contextMenuMessages } from '@/features/designer/contextMenu/messages'
import { isUngroupedBucket, projectTreeMenu } from '@/features/designer/contextMenu/projectTreeMenu'
import type { MenuCommand, ProjectTarget } from '@/features/designer/contextMenu/types'
import type { MenuActionTarget, MenuWindowServerDeps, PendingMenuAction } from '@/features/designer/contextMenu/attach/menuActions'
import type { ToastHostAction } from '@/components/ui/ToastHost.vue'
import { useProjectStore, useProjectTreeCommands } from '@/features/project'
import type { ExplorerGroup } from '@/features/project/explorer/projectExplorerTree'
import type { MobileActionEntry } from './MobileActionSheet.vue'
import { useMobileContext } from './mobileContext'
import { useMobileMessages } from './mobileMessages'
import type { MobileArchive } from './useMobileArchive'

/** The menu's windows, loaded when one is first asked for. */
export const MobileTreeMenuWindows = defineAsyncComponent(() => import('@/features/designer/contextMenu/attach/DesignerMenuActions.vue'))

interface RowBase {
  readonly projectId: string
  /** The row is still there; asked again right before a command runs. */
  alive(): boolean
}

type RowGroup = Pick<ExplorerGroup, 'id' | 'name' | 'moduleName' | 'archived' | 'flowTotal'>

export type MobileTreeRow = RowBase & (
  | { readonly kind: 'project' }
  | {
    readonly kind: 'group'
    /** As it was when its ⋯ was pressed. */
    readonly group: RowGroup
    /** As the latest tree has it; null once it is gone. */
    now(): RowGroup | null
  }
  | {
    readonly kind: 'flow'
    readonly groupId: string
    readonly flowId: string
    readonly name: string
    /** What the archive toast calls the Flow; absent = its name. */
    readonly title?: string
    /** The archive mark the row has now; it counts until the archive state is read. */
    archived(): boolean
    runStatus(): string | null
  }
)

export interface MobileTreeMenuOptions {
  readonly archive: MobileArchive
  /** The create dialogs of the screen with Project and Group rows. */
  newGroup?(projectId: string): void
  newFlow?(projectId: string, groupId: string): void
  /** Buttons after Undo in the archive toast. */
  toastActions?(): readonly ToastHostAction[]
}

const CONNECTED: readonly MenuCommand[] = [
  'project.newGroup', 'project.refresh', 'project.close',
  'group.newFlow', 'group.rename', 'group.baseBranch', 'group.archive', 'group.restore', 'group.delete',
  'flow.rename', 'flow.baseBranch', 'flow.archive', 'flow.restore', 'flow.delete',
]

function targetOf(row: MobileTreeRow): ProjectTarget {
  const { projectId } = row
  if (row.kind === 'project') return { kind: 'project', projectId, more: true }
  if (row.kind === 'flow') return { kind: 'flow', projectId, groupId: row.groupId, flowId: row.flowId }
  const { id, archived, flowTotal } = row.now() ?? row.group
  return { kind: 'group', projectId, groupId: id, archived: !!archived, ...(typeof flowTotal === 'number' ? { flowTotal } : {}) }
}

export function useMobileTreeMenu(options: MobileTreeMenuOptions) {
  const { archive } = options
  const projectStore = useProjectStore()
  const ctx = useMobileContext()
  const t = useMobileMessages('tree_menu', contextMenuMessages)

  const row = shallowRef<MobileTreeRow | null>(null)

  /** The row's menu from the state of now; null once the row is gone. */
  function build(at: MobileTreeRow) {
    if (!at.alive()) return null
    const target = targetOf(at)
    const { projectId } = at
    const flow = at.kind === 'flow' ? archive.flowView(at.flowId, at.runStatus(), at.archived()) : null
    return projectTreeMenu({
      target,
      available: {
        currentProject: projectStore.currentProjectId === projectId,
        gitEnabled: projectStore.knownGitEnabled[projectId],
        archived: flow?.archived,
        archiveEligible: flow?.eligible,
        archiveBusy: flow?.busy,
        archiveReason: flow?.reason,
        ...(target.kind === 'group' ? { groupArchived: target.archived, groupArchivable: !isUngroupedBucket(target) } : {}),
        ...(at.kind === 'group' ? { groupArchiveBusy: archive.groupIsBusy({ projectId, moduleName: at.group.moduleName }) } : {}),
      },
      connected: CONNECTED,
    })
  }

  const model = computed(() => (row.value ? build(row.value) : null))
  const items = computed<MobileActionEntry[]>(() => (model.value?.items ?? []).map((item) => (item.kind === 'separator'
    ? { kind: 'separator', key: item.key }
    : {
      kind: 'action', key: item.key, label: item.label ?? t(item.labelKey ?? ''), icon: item.icon,
      disabled: item.disabled, danger: item.danger, reason: item.tooltip,
    })))

  // ── the sheet ──
  const asked = ref(false)
  /** Closes by itself when the row goes. */
  const open = computed({ get: () => asked.value && model.value !== null, set: (next: boolean) => { asked.value = next } })

  function show(next: MobileTreeRow): void {
    row.value = next
    asked.value = model.value !== null
    if (asked.value && next.kind === 'flow') void archive.readFlow(next.flowId)
    // A Project not asked about Git yet: the Group's base branch joins the sheet once it answers "yes", and the
    // Flow's base branch leaves it once it answers "no".
    if (asked.value && next.kind !== 'project' && projectStore.knownGitEnabled[next.projectId] === undefined) {
      void projectStore.loadWorkBaseOptions(next.projectId).catch(() => { /* Not known: the sheet stays as it is; the next menu asks again. */ })
    }
  }

  // ── the windows ──
  const pending = shallowRef<PendingMenuAction | null>(null)
  const pendingRow = shallowRef<MobileTreeRow | null>(null)
  const baseBranch = shallowRef<{ readonly projectId: string; readonly flowId: string; readonly stillValid: () => boolean } | null>(null)
  const groupBaseBranch = shallowRef<{ readonly projectId: string; readonly groupId: string; readonly stillValid: () => boolean } | null>(null)
  let actionSeq = 0

  // The archive state was read when the menu opened. Once the row's archive mark changes under the open menu or one of
  // its windows (archived or restored elsewhere) that answer is old: it is read again, and the mark counts until then.
  const inUse = () => asked.value || !!pending.value || !!baseBranch.value || !!groupBaseBranch.value || !!archive.confirmDialog.value
  watch([row, () => (row.value?.kind === 'flow' ? row.value.archived() : null)], ([at], [before]) => {
    if (at?.kind === 'flow' && at === before && inUse()) void archive.readFlow(at.flowId)
  }, { flush: 'sync' })

  const commands = useProjectTreeCommands({
    changed: () => ctx.refreshTree(),
    groupRekeyed: ({ projectId, groupId, newGroupId, flowIds }) => ctx.rekeyFlow(projectId, { [groupId]: newGroupId }, flowIds),
    flowRenamed: (_projectId, flowId, name) => ctx.renameFlow(flowId, name),
    flowDisposed: (_projectId, flowId) => { if (ctx.closeFlow(flowId)) ctx.showHome('flows') },
  })

  // The row the window was opened on says first what its Group is now. The tree may be out of the cache for a moment (an
  // event dropped it, or it was never read): the row as it was pressed still says its name and key.
  const server: MenuWindowServerDeps = {
    ...commands,
    group: (projectId, groupId) => {
      const known = pendingRow.value
      const pressed = known?.kind === 'group' && known.group.id === groupId ? known : null
      return pressed?.now() ?? commands.group(projectId, groupId) ?? pressed?.group ?? null
    },
    flow: (projectId, flowId) => {
      const known = pendingRow.value
      return commands.flow(projectId, flowId) ?? (known?.kind === 'flow' && known.flowId === flowId ? known.name : null)
    },
    archiveGroup: (projectId, groupId) => {
      const group = server.group(projectId, groupId)
      return group
        ? archive.archiveGroupNow({ projectId, moduleName: group.moduleName, name: group.name, archived: false })
        : commands.archiveGroup(projectId, groupId)
    },
  }

  const actions = {
    pending,
    server,
    close: (seq: number) => { if (pending.value?.seq === seq) pending.value = null },
  }

  /** Runs a chosen item on the menu built again from now: a row that is gone or an item that is off does nothing. */
  function select(key: string): void {
    const at = row.value
    const command = at ? build(at)?.request(key)?.command : undefined
    if (!at || !command) return
    const { projectId } = at
    /** Asked right before the request a window or a confirmation sends. */
    const stillValid = () => (build(at)?.request(key) ?? null) !== null
    const openWindow = (target: MenuActionTarget) => {
      pendingRow.value = at
      pending.value = { seq: ++actionSeq, target, stillValid }
    }
    if (at.kind === 'project') {
      if (command === 'project.newGroup') options.newGroup?.(projectId)
      else if (command === 'project.refresh') ctx.refreshTree()
      else if (command === 'project.close') {
        projectStore.closeProject(projectId)
        ctx.closeFlowOf(projectId)
        ctx.showHome('projects')
      }
    } else if (at.kind === 'group') {
      const groupId = at.group.id
      const { moduleName, name, archived } = at.now() ?? at.group
      const group = { projectId, moduleName, name, archived: !!archived }
      if (command === 'group.newFlow') options.newFlow?.(projectId, groupId)
      else if (command === 'group.archive') archive.archiveGroup(group, { stillValid })
      else if (command === 'group.restore') void archive.restoreGroup(group)
      else if (command === 'group.baseBranch') groupBaseBranch.value = { projectId, groupId, stillValid }
      else if (command === 'group.rename' || command === 'group.delete') openWindow({ kind: command, projectId, groupId })
    } else {
      const { groupId, flowId } = at
      const flow = { projectId, flowId, name: at.title ?? at.name }
      if (command === 'flow.baseBranch') baseBranch.value = { projectId, flowId, stillValid }
      else if (command === 'flow.archive') {
        void archive.archiveFlow(flow, { runStatus: () => at.runStatus(), actions: options.toastActions?.(), stillValid })
      }
      else if (command === 'flow.restore') void archive.restoreFlow(flow)
      else if (command === 'flow.rename' || command === 'flow.delete') openWindow({ kind: command, projectId, groupId, flowId })
    }
  }

  return {
    open,
    items,
    show,
    select,
    actions,
    baseBranch,
    closeBaseBranch: () => { baseBranch.value = null },
    baseBranchSaved: () => ctx.refreshTree(),
    groupBaseBranch,
    closeGroupBaseBranch: () => { groupBaseBranch.value = null },
  }
}

export type MobileTreeMenu = ReturnType<typeof useMobileTreeMenu>
