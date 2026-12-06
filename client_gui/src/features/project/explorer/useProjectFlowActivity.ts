// F91-19: the run / chat marks of a Project's Flows — one read on open, again on the stream's first open, the events,
// a resync and `online` while the stream is not open.
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useProjectStore, type ProjectFlowActivity, type ProjectFlowRunStatus } from '@/features/project'
import { chatPendingIds } from '@/features/conversation/flowChatActivity'

export interface FlowActivityMark {
  run: ProjectFlowRunStatus | null
  chat: boolean
}

const EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'graph_run_status_changed'] as const

export function useProjectFlowActivity(project: () => string | null, enabled: () => boolean) {
  const store = useProjectStore()
  const server = ref<Record<string, ProjectFlowActivity>>({})
  const target = () => (enabled() ? project() : null)
  let ticket = 0
  let inFlight = false
  let again = false

  function read(): void {
    const pid = target()
    if (!pid) return
    if (inFlight) { again = true; return }
    inFlight = true
    const mine = ticket
    store.readProjectFlowActivity(pid).then(
      (flows) => { if (mine === ticket) server.value = Object.fromEntries(flows.map((flow) => [flow.groupId, flow])) },
      () => { /* A failed read keeps the marks shown. */ },
    ).finally(() => {
      if (mine !== ticket) return
      inFlight = false
      if (again) { again = false; read() }
    })
  }

  function reset(): void {
    ticket += 1
    inFlight = false
    again = false
    server.value = {}
  }

  watch(target, (pid, _prev, onCleanup) => {
    reset()
    if (!pid) return
    // Subscribe first, then read. On a stream already open that read sees everything the stream will not deliver. On
    // one still connecting the server does not hear the events until it opens, so a change between the read and that
    // open would be lost: the open reads once more (`live`; a reopen after a failed attempt resyncs instead).
    const stop = store.subscribeProjectEvents(pid, { events: EVENTS, event: read, resync: read, live: read })
    // `online` on an open stream is already the hub's resync (one read). While the stream reconnects the hub only
    // replaces it, so read now instead of waiting for its open (which resyncs again, for what it missed).
    const online = () => { if (!store.isProjectStreamOpen(pid)) read() }
    window.addEventListener('online', online)
    onCleanup(() => {
      stop()
      window.removeEventListener('online', online)
    })
    read()
  }, { immediate: true })

  // Like the tab: a chat being sent counts at once, and its end is read again from the server.
  const pending = computed(() => (target() ? new Set(chatPendingIds()) : new Set<string>()))
  watch(() => [...pending.value].sort().join('\n'), read)

  onScopeDispose(reset)

  function markOf(flowId: string): FlowActivityMark | null {
    const run = server.value[flowId]?.runStatus ?? null
    const chat = server.value[flowId]?.chatRunning === true || pending.value.has(flowId)
    return run || chat ? { run, chat } : null
  }

  return { markOf }
}
