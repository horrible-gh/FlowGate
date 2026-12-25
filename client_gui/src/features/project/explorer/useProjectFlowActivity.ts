// the run / chat marks of the Flows of one or more Projects (the project tree's open roots). Each Project has its own
// state: one read when it joins, again on its stream's first open, the events, a resync and `online` while the stream
// is not open. Projects that stay in the list are left alone when others join or leave.
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useProjectStore, type ProjectFlowActivity, type ProjectFlowRunStatus } from '@/features/project'
import { chatPendingIds } from '@/features/conversation/flowChatActivity'

export interface FlowActivityMark {
  run: ProjectFlowRunStatus | null
  chat: boolean
}

interface FollowedProject {
  inFlight: boolean
  again: boolean
  stop: () => void
}

const EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'graph_run_status_changed'] as const
const idsOf = (key: string): string[] => (key ? key.split('\n') : [])

export function useProjectFlowActivity(projects: () => readonly string[], enabled: () => boolean) {
  const store = useProjectStore()
  /** What the server answered, by Project and then by Flow. */
  const server = ref<Record<string, Record<string, ProjectFlowActivity>>>({})
  const followed = new Map<string, FollowedProject>()
  const targets = () => (enabled() ? projects() : [])

  function read(pid: string): void {
    const state = followed.get(pid)
    if (!state) return
    if (state.inFlight) { state.again = true; return }
    state.inFlight = true
    // A Project that left (and maybe came back with a new state) does not take the answer of its old read.
    const current = () => followed.get(pid) === state
    store.readProjectFlowActivity(pid).then(
      (flows) => { if (current()) server.value[pid] = Object.fromEntries(flows.map((flow) => [flow.groupId, flow])) },
      () => { /* A failed read keeps the marks shown. */ },
    ).finally(() => {
      if (!current()) return
      state.inFlight = false
      if (state.again) { state.again = false; read(pid) }
    })
  }

  function follow(pid: string): void {
    const again = () => read(pid)
    // Subscribe first, then read. On a stream already open that read sees everything the stream will not deliver. On
    // one still connecting the server does not hear the events until it opens, so a change between the read and that
    // open would be lost: the open reads once more (`live`; a reopen after a failed attempt resyncs instead).
    const stop = store.subscribeProjectEvents(pid, { events: EVENTS, event: again, resync: again, live: again })
    followed.set(pid, { inFlight: false, again: false, stop })
    read(pid)
  }

  function leave(pid: string): void {
    followed.get(pid)?.stop()
    followed.delete(pid)
    delete server.value[pid]
  }

  // `online` on an open stream is already the hub's resync (one read). While the stream reconnects the hub only
  // replaces it, so read now instead of waiting for its open (which resyncs again, for what it missed).
  function onOnline(): void {
    for (const pid of followed.keys()) if (!store.isProjectStreamOpen(pid)) read(pid)
  }

  watch(() => targets().join('\n'), (key) => {
    const now = new Set(idsOf(key))
    for (const pid of [...followed.keys()]) if (!now.has(pid)) leave(pid)
    for (const pid of now) if (!followed.has(pid)) follow(pid)
    // Adding the same listener again changes nothing, so there is never more than one.
    if (followed.size > 0) window.addEventListener('online', onOnline)
    else window.removeEventListener('online', onOnline)
  }, { immediate: true })

  // Like the tab: a chat being sent counts at once, and its end is read again from the server.
  const pending = computed(() => (targets().length > 0 ? new Set(chatPendingIds()) : new Set<string>()))
  watch(() => [...pending.value].sort().join('\n'), (key, previous) => {
    const now = idsOf(key)
    const before = idsOf(previous)
    const changed = [...now.filter((id) => !before.includes(id)), ...before.filter((id) => !now.includes(id))]
    // One Project reads on every change; of several, only the Projects of the Flows that changed (a Flow id starts with
    // its Project's id, which has no dot).
    for (const pid of followed.keys()) {
      if (followed.size === 1 || changed.some((id) => id.startsWith(`${pid}.`))) read(pid)
    }
  })

  onScopeDispose(() => {
    for (const pid of [...followed.keys()]) leave(pid)
    window.removeEventListener('online', onOnline)
  })

  function markOf(flowId: string): FlowActivityMark | null {
    const flow = Object.values(server.value).find((flows) => flows[flowId])?.[flowId]
    const run = flow?.runStatus ?? null
    const chat = flow?.chatRunning === true || pending.value.has(flowId)
    return run || chat ? { run, chat } : null
  }

  return { markOf }
}
