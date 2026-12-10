// Mounts the conversation panel over the in-memory source, with a project event stream the test controls.
import type { VueWrapper } from '@vue/test-utils'
import { ConversationPanel } from '@/features/conversation'
import type { ChatEventSubscription, SubscribeChatEvents } from '@/features/conversation/conversationEvents'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { conversationTurn, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, RECOVERY_SCOPE, createRecoverySource, type RecoverySourceOptions, type SourceFake } from '@testkit/seed/features/conversation/recoverySession'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

export interface RecoveryStream {
  subscribe: SubscribeChatEvents
  /** The stream reopened after a drop: every subscriber is told to read again. */
  reconnect: () => void
}

/** A project event stream that carries no frame; it only tells its subscribers about a reconnect when the test says so. */
export function recoveryStream(): RecoveryStream {
  const subscribers = new Set<ChatEventSubscription>()
  return {
    subscribe: (_projectId, subscription) => {
      subscribers.add(subscription)
      return () => { subscribers.delete(subscription) }
    },
    reconnect: () => { for (const subscriber of [...subscribers]) subscriber.resync?.() },
  }
}

/** The answers the panel and its composer ask for on their own when they open: permissions, quick messages, voice. */
export function servePanelBaseline(): void {
  resetCapabilities()
  apiFake.on('GET /api/v1/projects/:project/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer') }))
  apiFake.on('GET /api/v1/projects/:project/messages', apiFake.ok({ data: [] }))
  apiFake.on('GET /api/v1/voice/status', apiFake.ok({ enabled: false, state: 'not_installed', can_manage: false }))
  apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ services: [] }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: {} }))
}

export interface PanelOptions extends RecoverySourceOptions {
  /** Runs after the source exists and before the panel reads it: queue `once` answers here. */
  before?: (fake: SourceFake) => void
  /** Cut the composer out (it brings its own requests and the specs that do not type do not need it). */
  withoutComposer?: boolean
  /** The language of the screen texts (default ko). */
  locale?: 'ko' | 'ja' | 'en'
  /** The container shows the panel (default true). */
  active?: boolean
}

export interface OpenedPanel extends SourceFake {
  wrapper: VueWrapper
  session: ConversationSession
  stream: RecoveryStream
}

/** Chat A ("hello", "hi") listed first and chat B ("other"); anything in `init` replaces it. New objects each time: a test changes them. */
export function recoveryChats(): Partial<ConversationFakeData> {
  return {
    chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }, { id: RECOVERY_CHAT_B, title: 'B', updatedAt: null }],
    turns: {
      [RECOVERY_CHAT_A]: [conversationTurn(1, 'user', 'hello'), conversationTurn(2, 'ai', 'hi')],
      [RECOVERY_CHAT_B]: [conversationTurn(1, 'user', 'other')],
    },
  }
}

export async function openPanel(init: Partial<ConversationFakeData> = {}, open: PanelOptions = {}): Promise<OpenedPanel> {
  const fake = createRecoverySource({ ...recoveryChats(), ...init }, open)
  open.before?.(fake)
  servePanelBaseline()
  const stream = recoveryStream()
  const { wrapper } = await mountApp(ConversationPanel, {
    props: { projectId: RECOVERY_SCOPE.projectId, groupId: RECOVERY_SCOPE.groupId, source: fake.source, subscribeEvents: stream.subscribe, active: open.active ?? true },
    stubs: open.withoutComposer ? { ConversationComposer: true } : undefined,
    locale: open.locale,
  })
  await settle(2)
  const { session } = exposed<{ session: ConversationSession }>(wrapper)
  return { ...fake, wrapper, session, stream }
}
