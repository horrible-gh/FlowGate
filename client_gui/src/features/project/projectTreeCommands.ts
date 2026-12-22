// The Group / Flow commands of a project tree menu, shared by the Designer Shell and the mobile screen: each runs the
// store's server call, moves the recent lists with it and tells its screen what else changed. A refusal changes nothing.
import { buildExplorerProject, projectNodeId, type ExplorerGroup, type ExplorerProject } from './explorer/projectExplorerTree'
import { useProjectStore } from './store'
import type { SourceMutationRefusal } from './types'

export type ProjectTreeResult<T = void> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly refusal: SourceMutationRefusal }

/** A Group identifier change: the Group's node id and the id of each of its Flows (old → new). */
export interface ProjectGroupRekey {
  readonly projectId: string
  readonly groupId: string
  readonly newGroupId: string
  readonly flowIds: Readonly<Record<string, string>>
}

/** What a screen does after a change the server took; `changed` comes last. */
export interface ProjectTreeHooks {
  changed(projectId: string): void
  groupRekeyed(change: ProjectGroupRekey): void
  flowRenamed(projectId: string, flowId: string, name: string): void
  flowDisposed(projectId: string, flowId: string): void
}

/** The display tree of a Project from the store's cache; null / missing rows before it is read. */
export function useCachedProjectTree() {
  const projectStore = useProjectStore()

  function explorerProject(pid: string): ExplorerProject | null {
    const nodes = projectStore.getCachedGroupTree(pid)
    return nodes ? buildExplorerProject(nodes, projectNodeId(pid)) : null
  }

  function explorerGroup(pid: string, groupId: string): ExplorerGroup | null {
    const shown = explorerProject(pid)?.groups.find((group) => group.id === groupId)
    if (shown) return shown
    // an archived Group is only in the "include archived" tree the Explorer may be showing.
    const withArchived = projectStore.getCachedGroupTree(pid, false, true)
    return (withArchived ? buildExplorerProject(withArchived, projectNodeId(pid))?.groups.find((group) => group.id === groupId) : null) ?? null
  }

  /** the Group's module key — the Explorer's, else from its tree node id (`module:{project}:{key}`). */
  function groupModuleName(pid: string, groupId: string): string | null {
    const known = explorerGroup(pid, groupId)?.moduleName
    if (known) return known
    const prefix = `module:${pid}:`
    return groupId.startsWith(prefix) && groupId.length > prefix.length ? groupId.slice(prefix.length) : null
  }

  return { explorerProject, explorerGroup, groupModuleName }
}

const DONE = { ok: true, value: undefined } as const
const GROUP_GONE = { ok: false, refusal: { reason: 'not_found', status: null, code: null } } as const

export function useProjectTreeCommands(hooks: ProjectTreeHooks) {
  const projectStore = useProjectStore()
  const { explorerProject, explorerGroup, groupModuleName } = useCachedProjectTree()

  async function attempt<T>(work: () => Promise<T>): Promise<ProjectTreeResult<T>> {
    try {
      return { ok: true, value: await work() }
    } catch (error) {
      return { ok: false, refusal: projectStore.sourceRefusal(error) }
    }
  }

  /** A display-only archive / restore; other screens follow the server's group_view_refresh. */
  async function setGroupArchived(pid: string, groupId: string, archived: boolean): Promise<ProjectTreeResult> {
    const moduleName = groupModuleName(pid, groupId)
    if (!moduleName) return GROUP_GONE
    const result = await attempt(() => projectStore.setGroupArchived(pid, moduleName, archived))
    if (!result.ok) return result
    hooks.changed(pid)
    return DONE
  }

  return {
    attempt,
    group: (pid: string, groupId: string) => {
      const group = explorerGroup(pid, groupId)
      // its archive state and the server's count of all its Flows (the Delete Group window reads both).
      return group ? {
        name: group.name, moduleName: group.moduleName, archived: !!group.archived,
        ...(typeof group.flowTotal === 'number' ? { flowTotal: group.flowTotal } : {}),
      } : null
    },
    flow: (pid: string, flowId: string): string | null =>
      explorerProject(pid)?.groups.flatMap((group) => group.flows).find((flow) => flow.id === flowId)?.name ?? null,
    renameGroup: async (pid: string, groupId: string, title: string, identifier?: string): Promise<ProjectTreeResult> => {
      // the cached tree, else the row id's key — a change in another Project may have dropped its cached tree.
      const moduleName = groupModuleName(pid, groupId)
      if (!moduleName) return GROUP_GONE
      const result = await attempt(() => projectStore.renameGroup(pid, moduleName, title, identifier))
      if (!result.ok) return result
      projectStore.renameRecent('group', groupId, title)
      // an identifier change renamed the module key on the server — the Group node id
      // (`module:{project}:{identifier}`) and each Flow id. Recent lists and what is open follow the new ids.
      const { name, previousName, renamedGroups: flowIds } = result.value
      if (name !== previousName) {
        const newGroupId = groupId.endsWith(`:${previousName}`) ? `${groupId.slice(0, groupId.length - previousName.length)}${name}` : groupId
        projectStore.rekeyRecents(newGroupId !== groupId ? { [groupId]: newGroupId } : {}, flowIds)
        hooks.groupRekeyed({ projectId: pid, groupId, newGroupId, flowIds })
      }
      hooks.changed(pid)
      return DONE
    },
    archiveGroup: (pid: string, groupId: string) => setGroupArchived(pid, groupId, true),
    restoreGroup: (pid: string, groupId: string) => setGroupArchived(pid, groupId, false),
    /** An empty Group's delete; it leaves the recent list. */
    deleteGroup: async (pid: string, groupId: string): Promise<ProjectTreeResult> => {
      const moduleName = groupModuleName(pid, groupId)
      if (!moduleName) return GROUP_GONE
      const result = await attempt(() => projectStore.deleteGroup(pid, moduleName))
      if (!result.ok) return result
      projectStore.forgetRecentGroup(groupId)
      hooks.changed(pid)
      return DONE
    },
    renameFlow: async (pid: string, _groupId: string, flowId: string, title: string): Promise<ProjectTreeResult> => {
      const result = await attempt(() => projectStore.renameFlow(pid, flowId, title))
      if (!result.ok) return result
      projectStore.renameRecent('flow', flowId, title)
      hooks.flowRenamed(pid, flowId, title)
      hooks.changed(pid)
      return result
    },
    /** The existing dispose with its required reason. */
    disposeFlow: async (pid: string, _groupId: string, flowId: string, reason: string): Promise<ProjectTreeResult> => {
      const result = await attempt(() => projectStore.disposeFlow(pid, flowId, reason))
      if (!result.ok) return result
      projectStore.forgetRecentFlow(flowId)
      hooks.flowDisposed(pid, flowId)
      hooks.changed(pid)
      return result
    },
  }
}
