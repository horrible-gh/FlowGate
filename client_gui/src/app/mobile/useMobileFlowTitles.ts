import { onScopeDispose, watch } from 'vue'
import { useProjectStore } from '@/features/project'
import { useMobileContext } from './mobileContext'

// The mobile screens follow the server's Flow names as the PC Designer does (useFlowArchive): the server names a Flow
// after its first replies (reason `first_names`), or someone renames it, and says so with `group_view_refresh`.
// Events are hints, never state: the Project's tree is read again — the mobile tree through `refreshTree()`, here the
// names shown outside the tree: the open Flow's (chat head, Home, Git card) and the recent entries' (Home 「이어서 하기」
// shows the newest one). Followed: the current Project, the open Flow's Project and the Home entry's Project. Mounted
// once, by the mobile shell, so nothing is missed while the tree screen is not shown.
export function useMobileFlowTitles(): void {
  const ctx = useMobileContext()
  const projectStore = useProjectStore()

  const homeEntry = () => projectStore.recentFlows[0] ?? null

  // the Flows of `projectId` whose name is shown from here: the recent entries and the open Flow.
  function shownFlows(projectId: string): string[] {
    const ids = projectStore.recentFlows.filter((entry) => entry.projectId === projectId).map((entry) => entry.id)
    const flow = ctx.state.flow
    if (flow && flow.projectId === projectId && !ids.includes(flow.flowId)) ids.push(flow.flowId)
    return ids
  }

  // One tree read answers every shown Flow of the Project; only the latest read of a Project applies.
  const readSeq = new Map<string, number>()
  let disposed = false
  async function readNames(projectId: string, force: boolean): Promise<void> {
    const seq = (readSeq.get(projectId) ?? 0) + 1
    readSeq.set(projectId, seq)
    try {
      const nodes = await projectStore.fetchGroupTree(projectId, { includeTerminal: true, includeArchived: true, force })
      if (disposed || readSeq.get(projectId) !== seq) return
      for (const flowId of shownFlows(projectId)) {
        const node = nodes.find((n) => n.kind === 'group' && n.id === flowId && !n.discarded)
        // the name the tree rows show (projectExplorerTree: a Flow row's `label`).
        const name = node?.label || node?.title
        if (!name) continue
        ctx.renameFlow(flowId, name)
        if (projectStore.recentFlows.some((entry) => entry.id === flowId && entry.name !== name)) {
          projectStore.renameRecent('flow', flowId, name)
        }
      }
    } catch { /* the shown names stay; the next event or resync reads again. */ }
  }

  function treeChanged(projectId: string, groupId: string | null): void {
    projectStore.invalidateGroupTree(projectId)
    ctx.refreshTree()
    const shown = shownFlows(projectId)
    if (shown.length && (!groupId || shown.includes(groupId))) void readNames(projectId, true)
  }

  const subscriptions = new Map<string, () => void>()
  const followed = () => [...new Set([projectStore.currentProjectId, ctx.state.flow?.projectId, homeEntry()?.projectId]
    .filter((id): id is string => !!id))]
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

  // A Flow opened from a recent entry (Home resume entry, a notification) may carry a name from before the server named it.
  const stopOpen = watch(() => (ctx.state.flow ? `${ctx.state.flow.projectId}\n${ctx.state.flow.flowId}` : ''), (key) => {
    if (!key) return
    void readNames(key.split('\n')[0], false)
  }, { immediate: true })

  // Home 「이어서 하기」 shows the stored name of the newest recent entry, which may predate a rename made while the app
  // was closed or while nothing was open: read it when the screen starts and when another entry becomes the newest.
  const stopHome = watch(() => (homeEntry() ? `${homeEntry()!.projectId}\n${homeEntry()!.id}` : ''), (key) => {
    if (!key) return
    void readNames(key.split('\n')[0], false)
  }, { immediate: true })

  onScopeDispose(() => {
    stopFollow()
    stopOpen()
    stopHome()
    for (const stop of subscriptions.values()) stop()
    subscriptions.clear()
    disposed = true
  })
}
