// Mounts the chat composer for the quick message row specs, with the row's write answers and the teleported dialog helpers.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { vi } from 'vitest'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { serveComposerReplies, type ComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'

export const PROJECT = 'p'
const FLOW = 'p.m.0001'
const CHAT = 'p.m.0001.0002-CH'

export const qm = (id: number, title: string, message: string, kind: 'sticky' | 'once', sortOrder = id): QuickMessage =>
  ({ id, title, message, kind, sortOrder })
export const LIST = [qm(1, '근거', '근거를 붙여 주세요.', 'sticky'), qm(2, '짧게', '짧게 답해 주세요.', 'once'), qm(3, '표로', '표로 정리해 주세요.', 'once')]

export async function mountComposer(props: Record<string, unknown> = {}, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(ConversationComposer, {
    props: {
      chatId: CHAT, projectId: PROJECT, groupId: FLOW, disabled: false, settings: DEFAULT_CHAT_SETTINGS,
      savingSettings: false, pendingSourceMode: null, providers: [], selectedProviderId: '', providersStatus: 'ready',
      hasProviders: false, sending: false, running: false, runStarting: false, cancelling: false, copyingMention: false,
      manualCopyText: null, onSend: vi.fn(async () => true), ...props,
    },
    locale,
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
  return wrapper
}

/** Default answers of the row's writes: a created or changed row comes back as sent; a delete succeeds. A spec adds a later route to refuse. */
export function serveRowWrites(createdId = 10): void {
  apiFake.on('POST /api/v1/projects/:id/messages', (request: RecordedRequest) => apiFake.ok({ id: createdId, ...(request.body as Record<string, unknown>) }))
  apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', (request: RecordedRequest) => {
    const id = Number(request.path.split('/').at(-1))
    return apiFake.ok({ id, sort_order: id, ...(request.body as Record<string, unknown>) })
  })
  apiFake.on('DELETE /api/v1/projects/:id/messages/:mid', apiFake.ok({ detail: 'deleted' }))
}

/** Mounts the composer with the row's rows and answers and waits for the row's first read to finish. */
export async function openRow(rows: QuickMessage[], options: ComposerReplies = {}, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  serveComposerReplies(rows, options)
  serveRowWrites()
  const w = await mountComposer({}, locale)
  await waitUntil(() => listCalls().length > 0)
  await settle(3)
  return w
}

export const openWithEdit = (rows: QuickMessage[] = LIST, locale: 'ko' | 'en' | 'ja' = 'ko') => openRow(rows, { canEdit: true }, locale)

const messagePath = `/api/v1/projects/${PROJECT}/messages`
export const listCalls = (): RecordedRequest[] => apiFake.requests.filter((r) => r.method === 'GET' && r.path === messagePath)
export const writes = (method: string): RecordedRequest[] => apiFake.requests.filter((r) => r.method === method && r.path.startsWith(messagePath))

export const items = (w: VueWrapper) => w.findAll('[data-test="conv-quick-item"]')
export const buttons = (w: VueWrapper) => w.findAll('[data-test="conv-quick-btn"]')
export const titles = (w: VueWrapper) => buttons(w).map((b) => b.text())
export const add = (w: VueWrapper) => w.find('[data-test="conv-quick-add"]')
export const editToggle = (w: VueWrapper) => w.find('[data-test="conv-quick-edit"]')

// the windows are teleported to <body>
export const dom = (selector: string) => {
  const el = document.body.querySelector(selector)
  return el ? new DOMWrapper(el) : null
}
export const dialog = () => dom('[data-test="qm-dialog"]')
export const confirmButtons = () => [...document.body.querySelectorAll('.ui-confirm-actions button')].map((el) => new DOMWrapper(el))

export async function fill(title: string, message: string): Promise<void> {
  await dom('[data-test="qm-title"]')!.setValue(title)
  await dom('[data-test="qm-message"]')!.setValue(message)
}
