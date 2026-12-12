import { onBeforeUnmount, shallowRef, watch, type ShallowRef } from 'vue'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { fetchFlowActivity, type ProjectFlowActivity } from './notificationApi'

// F57-3 (0057 0001-R 4.3.2, Q-9) — the AI activity of every Flow of the project the Designer shows, for the bell: read
// from `/ai-invoke/flow-activity` (every viewer of the project gets it, whoever started the AI), so a Flow that is not
// open in this Designer still turns the bell's progress mark on and lists its "<card name> · Q Answer" rows. Read like the
// bell's own badge reads: at once, on the project's pushed events (an AI started / finished, a question asked /
// answered, a Flow view refresh) and every POLL_MS, as background reads (no permission round). A failed read keeps
// what was last known (unknown is not "no AI"); another project, or none, clears it.
export const PROJECT_FLOW_ACTIVITY_POLL_MS = 5000

export function useProjectFlowActivity(projectId: () => string | null | undefined): Readonly<ShallowRef<ProjectFlowActivity | null>> {
  const activity = shallowRef<ProjectFlowActivity | null>(null)
  let generation = 0, timer: ReturnType<typeof setInterval> | undefined, unsubscribe: (() => void) | undefined
  watch(projectId, () => {
    const ticket = ++generation, pid = projectId()
    clearInterval(timer); unsubscribe?.(); activity.value = null
    if (!pid) return
    let loading = false, queued = false
    const reload = async () => {
      if (loading) { queued = true; return }
      loading = true; queued = false
      try {
        const next = await fetchFlowActivity(pid, { background: true })
        if (ticket === generation) activity.value = next
      } catch {
        // an unreadable answer (an older server, a refused read) leaves the last known activity
      } finally {
        loading = false
      }
      if (queued && ticket === generation) void reload()
    }
    unsubscribe = subscribeProjectEvents(pid, { events: ['ai_invoke_started', 'ai_invoke_finished', 'qna_q_registered', 'qna_answer_registered', 'group_view_refresh'], event: () => { void reload() }, resync: () => { void reload() } })
    timer = setInterval(() => { void reload() }, PROJECT_FLOW_ACTIVITY_POLL_MS)
    void reload()
  }, { immediate: true })
  onBeforeUnmount(() => { generation++; clearInterval(timer); unsubscribe?.() })
  return activity
}
