import { onScopeDispose, watch } from 'vue'
import { useProjectStore } from '@/features/project'
import { useMobileContext } from './mobileContext'

// The mobile screens follow the server's Flow names as the PC Designer does (useFlowArchive): the server names a Flow
// after its first replies (reason `first_names`), or someone renames it, and says so with `group_view_refresh`.
// Events are hints, never state: the Project's tree is read again — the mobile tree through `refreshTree()`, the open
// Flow's name (chat head, Home, Git card) here. Followed: the current Project and the open Flow's Project. Mounted once,
// by the mobile shell, so nothing is missed while the tree screen is not shown.
export function useMobileFlowTitles(): void {
  const ctx = useMobileContext()
  const projectStore = useProjectStore()

  let nameSeq = 0
  async function readFlowName(projectId: string, flowId: string, force: boolean): Promise<void> {
    const seq = ++nameSeq
    try {
      const nodes = await projectStore.fetchGroupTree(projectId, { includeTerminal: true, includeArchived: true, force })
      if (seq !== nameSeq) return
      const node = nodes.find((n) => n.kind === 'group' && n.id === flowId && !n.discarded)
      // the name the tree rows show (projectExplorerTree: a Flow row's `label`).
      const name = node?.label || node?.title
      if (!name) return
      ctx.renameFlow(flowId, name)
      projectStore.renameRecent('flow', flowId, name)
    } catch { /* the shown name stays; the next event or resync reads again. */ }
  }

  function treeChanged(projectId: string, groupId: string | null): void {
    projectStore.invalidateGroupTree(projectId)
    ctx.refreshTree()
    const flow = ctx.state.flow
    if (flow && flow.projectId === projectId && (!groupId || groupId === flow.flowId)) {
      void readFlowName(flow.projectId, flow.flowId, true)
    }
  }

  const subscriptions = new Map<string, () => void>()
  const followed = () => [...new Set([projectStore.currentProjectId, ctx.state.flow?.projectId].filter((id): id is string => !!id))]
  const stopFollow = watch(() => followed().join('\n'), (key) => {
    const ids = key ? key.split('\n') : []
    for (const [pid, stop] of [...subscriptions]) {
      if (ids.includes(pid)) continue
      stop()
      subscriptions.delete(pid)
    }
    for (const pid of ids) {
      if (subscriptions.has(pid)) continue
      subscriptions.set(pid, projectStore.subscribeProjectEvents(pid, {
        events: ['group_view_refresh'],
        event: (frame) => treeChanged(pid, frame.groupId),
        resync: () => treeChanged(pid, null),
      }))
    }
  }, { immediate: true })

  // A Flow opened from a recent entry (Home 「이어서」, a notification) may carry a name from before the server named it.
  const stopOpen = watch(() => (ctx.state.flow ? `${ctx.state.flow.projectId}\n${ctx.state.flow.flowId}` : ''), (key) => {
    nameSeq += 1
    if (!key) return
    const [projectId, flowId] = key.split('\n')
    void readFlowName(projectId, flowId, false)
  }, { immediate: true })

  onScopeDispose(() => {
    stopFollow()
    stopOpen()
    for (const stop of subscriptions.values()) stop()
    subscriptions.clear()
    nameSeq += 1
  })
}
