// The project event stream as the panel's `subscribeEvents` prop sees it: subscriptions by project, frames delivered by hand.
import type { ChatEventFrame, ChatEventSubscription, SubscribeChatEvents } from '@/features/conversation/conversationEvents'

export interface PanelEventHub {
  /** Hand this to the panel as `subscribeEvents`. */
  subscribe: SubscribeChatEvents
  /** Every subscription made so far, with the project and the event names it listens to. */
  subscribed: { projectId: string; events: readonly string[] }[]
  /** Subscriptions that were not unsubscribed yet. */
  liveCount: () => number
  /** One server frame, delivered to the live subscriptions that listen to its type. */
  emit: (frame: Partial<ChatEventFrame> & { type: string }) => void
  /** The stream reconnected: every live subscription is told to resync. */
  resync: () => void
}

export function panelEventHub(): PanelEventHub {
  const entries: { projectId: string; subscription: ChatEventSubscription; active: boolean }[] = []
  const live = () => entries.filter((entry) => entry.active)
  return {
    subscribe: (projectId, subscription) => {
      const entry = { projectId, subscription, active: true }
      entries.push(entry)
      return () => { entry.active = false }
    },
    get subscribed() {
      return entries.map((entry) => ({ projectId: entry.projectId, events: entry.subscription.events }))
    },
    liveCount: () => live().length,
    emit: (frame) => {
      const full: ChatEventFrame = { payload: {}, groupId: null, docId: null, ...frame }
      for (const entry of live()) if (entry.subscription.events.includes(full.type)) entry.subscription.event(full)
    },
    resync: () => {
      for (const entry of live()) entry.subscription.resync?.()
    },
  }
}
