// Mounting the notification popover and the helpers its specs share: the project event stream, the question-row
// stand-in, the request count and the reset of the screen state that outlives a test.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import DesignerNotifications from '@/features/notifications/DesignerNotifications.vue'
import NotificationAiDetailHost from '@/features/notifications/NotificationAiDetailHost.vue'
import NotificationAiTab from '@/features/notifications/NotificationAiTab.vue'
import type { AiNotification } from '@/features/notifications/notificationApi'
import { closeAiNotificationDetail } from '@/features/notifications/aiNotificationDetailWindow'
import { closeAllDocumentWindows } from '@/features/documentWindow/documentWindows'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

/** Stands in for a question document row: one list line with a marker and the title of the first question. */
export const questionRowStub = defineComponent({
  name: 'NotificationQuestionDocument',
  props: { rows: { type: Array, default: () => [] } },
  setup(props) {
    return () => h('li', { 'data-test': 'notification-question' }, [h('span', 'T'), (props.rows as { title: string }[])[0]?.title])
  },
})

export interface OpenedNotifications {
  wrapper: VueWrapper
  anchor: HTMLButtonElement
  events: EventSourceFake
}

/**
 * Open the popover while the project `p` is open and wait for its first read. The project event stream is faked, so
 * `events.latest()` is the stream the popover subscribed to. The question rows are stand-ins that read and subscribe to
 * nothing; `realQuestionRows` draws the real ones (serve their documents with `serveQuestionDocument`).
 */
export async function openNotifications(
  props: Record<string, unknown> = {},
  locale: 'ko' | 'en' | 'ja' = 'ko',
  { realQuestionRows = false }: { realQuestionRows?: boolean } = {},
): Promise<OpenedNotifications> {
  const events = eventSourceFake()
  const anchor = document.createElement('button')
  document.body.append(anchor)
  const { wrapper } = await mountApp(DesignerNotifications, {
    props: { projectId: 'p', anchor, ...props },
    stubs: realQuestionRows ? {} : { NotificationQuestionDocument: questionRowStub },
    locale,
  })
  await settle(2)
  return { wrapper, anchor, events }
}

/** One server event on the project stream, as the popover hears it. */
export function sendProjectEvent(events: EventSourceFake, type: string, groupId = 'p.m.1'): void {
  events.latest().emit({ group_id: groupId, payload: {} }, { event: type })
}

/** How many reads the server received so far. */
export const readCount = (): number => apiFake.requests.filter((request) => request.method === 'GET').length

/** Requests of the given path (without the query), oldest first. */
export const requestsTo = (path: string) => apiFake.requests.filter((request) => request.path === path)

/** The document windows, the AI detail window and the like outlive a test; close them before the next one. */
export function resetNotificationScreens(): void {
  closeAllDocumentWindows()
  closeAiNotificationDetail()
}

/** The AI tab and the detail window host side by side, as the Designer header draws them. */
export async function mountAiScreen(items: AiNotification[], locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const Screen = defineComponent({
    props: { items: { type: Array, default: () => [] } },
    setup(props) {
      return () => [
        h(NotificationAiTab, { items: props.items as AiNotification[] }),
        h(NotificationAiDetailHost),
      ]
    },
  })
  const { wrapper } = await mountApp(Screen, { props: { items }, locale })
  return wrapper
}
