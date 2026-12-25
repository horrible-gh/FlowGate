import { onBeforeUnmount, shallowRef, watch, type ShallowRef } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { fetchFlowActivity, type ProjectFlowActivity } from './notificationApi'

// the AI activity of every Flow of every project the person may read, for the bell: read
// from `/ai-invoke/flow-activity` (every viewer of a project gets it, whoever started the AI), so a Flow that is not
// open in this Designer still turns the bell's progress mark on and lists its "<card name> · Q Answer" rows. Read like the
// bell's own badge reads: at once, on the open project's pushed events (an AI started / finished, a question asked /
// answered, a Flow view refresh) and every POLL_MS, as background reads (no permission round); the other projects are
// not subscribed to, the poll brings their changes. A failed read keeps what was last known (unknown is not "no AI"),
// and so does a project switch; another person starts over.
export const PROJECT_FLOW_ACTIVITY_POLL_MS = 5000

export function useProjectFlowActivity(projectId: () => string | null | undefined): Readonly<ShallowRef<ProjectFlowActivity | null>> {
  const activity = shallowRef<ProjectFlowActivity | null>(null)
  const { user } = useCurrentUser()
  let generation = 0, timer: ReturnType<typeof setInterval> | undefined, unsubscribe: (() => void) | undefined
  let reload = async () => {}
  watch(() => user.value?.username ?? null, () => {
    const ticket = ++generation
    clearInterval(timer); activity.value = null
    let loading = false, queued = false
    const read = async () => {
      if (loading) { queued = true; return }
      loading = true; queued = false
      try {
        const next = await fetchFlowActivity(null, { background: true })
        if (ticket === generation) activity.value = next
      } catch {
        // an unreadable answer (an older server, a refused read) leaves the last known activity
      } finally {
        loading = false
      }
      if (queued && ticket === generation) void read()
    }
    reload = read
    timer = setInterval(() => { void read() }, PROJECT_FLOW_ACTIVITY_POLL_MS)
    void read()
  }, { immediate: true })
  watch(projectId, (pid) => {
    unsubscribe?.()
    unsubscribe = pid ? subscribeProjectEvents(pid, { events: ['ai_invoke_started', 'ai_invoke_finished', 'qna_q_registered', 'qna_answer_registered', 'group_view_refresh'], event: () => { void reload() }, resync: () => { void reload() } }) : undefined
  }, { immediate: true })
  onBeforeUnmount(() => { generation++; clearInterval(timer); unsubscribe?.() })
  return activity
}
