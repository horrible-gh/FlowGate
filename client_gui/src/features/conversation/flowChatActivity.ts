import { computed, getCurrentInstance, onScopeDispose, reactive, watch } from 'vue'
import { useProjectStore } from '@/features/project'
import { finishedRunFailed } from './runAssessment'

// Local admission and server execution are separate: cancelling is still active until confirmed.
const pending = reactive<Record<string, number>>({})
export function beginChatActivity(groupId: string): () => void {
  pending[groupId] = (pending[groupId] ?? 0) + 1
  return () => { pending[groupId] = Math.max(0, (pending[groupId] ?? 1) - 1) }
}
/** the Flows a chat is being sent in (reactive); the project tree counts them like the tab. */
export function chatPendingIds(): string[] {
  return Object.keys(pending).filter((id) => (pending[id] ?? 0) > 0)
}

/**
 * `onFinish` hears every chat (CH) run of an open Flow that the server reports finished, and
 * whether it failed (finishedRunFailed), before the activity it ends is read again.
 */
export function useFlowChatActivity(project: () => string | null | readonly string[], flows: () => readonly string[],
  onFinish?: (groupId: string, failed: boolean) => void) {
  // the Projects of the open tabs (one or more), as one key.
  const projectKey = () => {
    const value = project()
    return (typeof value === 'string' ? [value] : value ? [...value] : []).filter(Boolean).sort().join('\n')
  }
  const active = reactive<Record<string, boolean>>({})
  const tickets = new Map<string, number>()
  const pinia = getCurrentInstance()?.appContext.config.globalProperties.$pinia
  const store = pinia ? useProjectStore(pinia) : null
  let disposed = false
  const projectOf = (id: string) => id.split('.', 1)[0]!
  const reading = new Set<string>(), again = new Set<string>()
  async function refresh(pid: string) {
    if (!store) return
    if (reading.has(pid)) { again.add(pid); return }
    const asked = new Map(flows().filter(id => projectOf(id) === pid).map(id => [id, (tickets.get(id) ?? 0) + 1]))
    if (!asked.size) return
    reading.add(pid)
    const key = projectKey()
    for (const [id, ticket] of asked) tickets.set(id, ticket)
    try {
      const answer = await store.readProjectFlowActivity(pid)
      if (disposed || projectKey() !== key) return
      const open = new Set(flows()), chatting = new Set(answer.filter(flow => flow.chatRunning).map(flow => flow.groupId))
      for (const [id, ticket] of asked) if (open.has(id) && tickets.get(id) === ticket) active[id] = chatting.has(id)
    } catch { /* A failed read is not evidence that a chat finished. */ }
    finally {
      reading.delete(pid)
      if (again.delete(pid) && !disposed) void refresh(pid)
    }
  }
  const refreshAll = () => { for (const pid of new Set(flows().map(projectOf))) void refresh(pid) }
  // a tab that stays open keeps its state; a closed one drops it whenever the tab list changes (another tab of
  // the same Project may stay open), and a read of it still under way is not taken — reopened, it shows no chat until
  // its new read answers.
  function dropClosed() {
    const open = new Set(flows())
    for (const id of Object.keys(active)) if (!open.has(id)) delete active[id]
    for (const id of [...tickets.keys()]) if (!open.has(id)) tickets.set(id, (tickets.get(id) ?? 0) + 1)
  }
  watch(projectKey, (key, _, cleanup) => {
    tickets.clear()
    dropClosed()
    if (!key || !store) return
    const stops = key.split('\n').map((pid) => store.subscribeProjectEvents(pid, {
      events: ['ai_invoke_started', 'ai_invoke_finished'],
      event: frame => {
        const id = frame.groupId ?? String(frame.payload.group_id ?? '')
        if (!flows().includes(id)) return
        if (frame.type === 'ai_invoke_finished' && onFinish) {
          const p = frame.payload as { doc_ref?: unknown; action_scope?: unknown; end_reason?: unknown; exit_code?: unknown }
          if ((typeof p.doc_ref === 'string' && p.doc_ref.endsWith('-CH')) || p.action_scope === 'chat') {
            onFinish(id, finishedRunFailed(typeof p.end_reason === 'string' ? p.end_reason : null, p.exit_code))
          }
        }
        // Re-read all live CH runs: an old finish must never clear a newer run.
        void refresh(projectOf(id))
      },
      resync: () => { void refresh(pid) },
    }))
    cleanup(() => { for (const stop of stops) stop() })
  }, { immediate: true })
  watch(() => [projectKey(), ...flows()], () => { dropClosed(); refreshAll() }, { immediate: true })
  watch(() => ({ ...pending }), refreshAll)
  const online = () => {
    for (const pid of new Set(flows().map(projectOf))) if (!store?.isProjectStreamOpen(pid)) void refresh(pid)
  }
  if (typeof window !== 'undefined') window.addEventListener('online', online)
  onScopeDispose(() => {
    disposed = true
    if (typeof window !== 'undefined') window.removeEventListener('online', online)
  })
  return computed(() => Object.fromEntries(flows().map(id => [id, active[id] === true || (pending[id] ?? 0) > 0])))
}
