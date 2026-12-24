import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { qaOpenItems } from '@/features/document'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { fetchAccountNotificationFeed, fetchActiveRuns } from './notificationApi'
// Where an item belongs is not news: renaming a project or a Flow must not mark the bell.
const PLACE_FIELDS = new Set(['projectId', 'projectName', 'flowTitle', 'project_id', 'project_name', 'flow_title'])
const contentOf = (item: unknown): string => JSON.stringify(item, (key, value) => PLACE_FIELDS.has(key) ? undefined : value)
// The bell's mark is the person's: it covers every project the person may read, stays over a project switch and goes only
// when the bell is opened. Another person starts over. `projectId` is the open project, the only one whose pushed events
// are heard; the changes of the other projects come with the poll.
export function useNotificationBadge(projectId: () => string | null | undefined, isOpen: () => boolean = () => false) {
  const unseen = ref(false)
  const { user } = useCurrentUser()
  let acknowledgement = 0
  watch(isOpen, open => { acknowledgement++; if (open) unseen.value = false }, { flush: 'sync' })
  let generation = 0, timer: ReturnType<typeof setInterval> | undefined, unsubscribe: (() => void) | undefined
  let reload = async () => {}
  watch(() => user.value?.username ?? null, () => {
    const ticket = ++generation
    clearInterval(timer); unseen.value = false
    let loading = false, queued = false
    const snapshots: (string | undefined)[] = []
    const read = async () => {
      if (loading) { queued = true; return }
      loading = true; queued = false
      const observedAcknowledgement = acknowledgement, startedOpen = isOpen()
      // The bell's own reads (timer, pushed events, first look) are background reads: they do not start a permission
      // round (shared/api BackgroundReadOption), so an open project no longer re-reads /auth/me every 5 seconds.
      const background = { background: true }
      const results = await Promise.allSettled([fetchActiveRuns(background), qaOpenItems(null, background), fetchAccountNotificationFeed(background)])
      loading = false
      if (ticket !== generation) return
      results.forEach((result, index) => {
        // A failed read is unknown, not an empty snapshot or a new notification.
        if (result.status !== 'fulfilled') return
        let items: readonly unknown[]
        if (index === 2) {
          const feed = result.value as Awaited<ReturnType<typeof fetchAccountNotificationFeed>>
          if (feed.degraded_sections?.includes('ai_runs')) return
          items = feed.ai_invoke_runs?.items ?? []
        } else items = result.value as readonly unknown[]
        const snapshot = JSON.stringify(items.map(contentOf).sort())
        if (snapshots[index] !== undefined && snapshots[index] !== snapshot && !startedOpen && !isOpen() && observedAcknowledgement === acknowledgement) unseen.value = true
        snapshots[index] = snapshot
      })
      if (isOpen()) unseen.value = false
      if (queued) void read()
    }
    reload = read
    timer = setInterval(() => { void read() }, 5000); void read()
  }, { immediate: true })
  watch(projectId, pid => {
    unsubscribe?.()
    unsubscribe = pid ? subscribeProjectEvents(pid, { events: ['ai_invoke_started', 'ai_invoke_finished', 'qna_q_registered', 'qna_answer_registered', 'group_view_refresh'], event: () => { void reload() }, resync: () => { void reload() } }) : undefined
  }, { immediate: true })
  onBeforeUnmount(() => { generation++; clearInterval(timer); unsubscribe?.() })
  return computed(() => unseen.value)
}
