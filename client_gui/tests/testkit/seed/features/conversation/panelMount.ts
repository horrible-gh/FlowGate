// Mounts ConversationPanel over an in-memory ConversationSource and answers the HTTP its composer makes on mount.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { ConversationPanel } from '@/features/conversation'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { createConversationSourceFake, type ConversationCall, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'

export const PANEL_PROJECT = 'p'
export const PANEL_FLOW = 'p.m.0001'
/** The scope the panel hands to the source for the default props. */
export const PANEL_SCOPE = { projectId: PANEL_PROJECT, groupId: PANEL_FLOW }

/**
 * The server answers behind the panel's composer: the project's permissions and commit message style, the quick message
 * row and the voice state. Everything is allowed, the style is the default, the quick message row is empty and voice
 * input is not installed.
 */
export function servePanelRoutes(): void {
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer') }))
  apiFake.on('GET /api/v1/projects/:id/settings', apiFake.ok({ commit_message_mode: 'default', commit_message_style: '' }))
  apiFake.on('GET /api/v1/me/quick-messages', apiFake.ok({ data: [] }))
  apiFake.on('GET /api/v1/voice/status', apiFake.ok({ enabled: false, state: 'not_installed', can_manage: false }))
  apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ services: [] }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: {} }))
}

// The panel also checks for another live chat in the group. These mounts have no other live run.
export function serveIdlePanelRoutes(): void {
  servePanelRoutes()
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
}

export interface MountedPanel {
  wrapper: VueWrapper
  source: ConversationSource
  data: ConversationFakeData
  calls: ConversationCall[]
  once: (method: keyof ConversationSource & string, replacement: (...args: any[]) => unknown) => void
  /** The first element inside the panel with this `data-test`. */
  find: (id: string) => ReturnType<VueWrapper['find']>
  findAll: (id: string) => ReturnType<VueWrapper['findAll']>
  /** The same lookup over the whole document, for the windows the panel opens outside its own box. */
  windowFind: (id: string) => DOMWrapper<Element>
}

/**
 * Mount the panel (Flow `PANEL_FLOW` of project `PANEL_PROJECT` unless `props` say otherwise) and wait for its first reads.
 * `prepare` gets the source fake before the mount, for answers that must differ from the first read on (`once`).
 */
export async function mountPanel(
  init: Partial<ConversationFakeData> = {},
  props: Record<string, unknown> = {},
  overrides: Partial<ConversationSource> = {},
  prepare: (fake: ReturnType<typeof createConversationSourceFake>) => void = () => undefined,
): Promise<MountedPanel> {
  resetCapabilities()
  servePanelRoutes()
  const fake = createConversationSourceFake(init, overrides)
  prepare(fake)
  const { wrapper } = await mountApp(ConversationPanel, {
    props: { projectId: PANEL_PROJECT, groupId: PANEL_FLOW, source: fake.source, ...props },
  })
  await settle(2)
  return {
    wrapper,
    ...fake,
    find: (id) => wrapper.find(`[data-test="${id}"]`),
    findAll: (id) => wrapper.findAll(`[data-test="${id}"]`),
    windowFind: (id) => new DOMWrapper(document.body).find(`[data-test="${id}"]`),
  }
}

/** The arguments of every call of one source method, oldest first. */
export function callsOf(calls: readonly ConversationCall[], method: string): unknown[][] {
  return calls.filter((call) => call.method === method).map((call) => call.args)
}

/** The session the panel opens with `defineExpose`. */
export function panelSession(wrapper: VueWrapper): ConversationSession {
  return exposed<{ session: ConversationSession }>(wrapper).session
}
