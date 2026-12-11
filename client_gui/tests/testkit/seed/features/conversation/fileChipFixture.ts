// Shared fixtures of the file-chip specs: the Flow's attachment routes, the link states of a turn, the container's
// attachment window and the message mount.
import type { VueWrapper } from '@vue/test-utils'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { ATTACHMENT_LINK_CONTEXT, type ConversationTurn, type TurnAttachmentLink } from '@/features/conversation/types'

export const FLOW = 'p.m.0074'
export const KEY_MD = 'ZG9jMQpyZXBvcnQubWQ'
export const KEY_PNG = 'ZG9jMQpzaG90LnBuZw'
export const KEY_OLD = 'ZG9jMQpvbGRfZHJhZnQubWQ'
export const KEY_NEW = 'ZG9jMgpzcGVjLm1k'
export const KEY_GONE = 'ZG9jMQpzcGVjLm1k'

/** The attachment window's own address of one file of the Flow. */
export const flowFile = (key: string): string => `/api/v1/flows/${FLOW}/attachments/${key}`

export const available = (key: string, name: string, size: number): TurnAttachmentLink => ({ key, status: 'available', name, size, replacementKey: null })
export const deleted = (key: string, name: string | null): TurnAttachmentLink => ({ key, status: 'deleted', name, size: null, replacementKey: null })
export const replaced = (key: string, name: string, size: number, replacementKey: string): TurnAttachmentLink => ({ key, status: 'replaced', name, size, replacementKey })

export function turnOf(speaker: 'user' | 'ai', body: string, attachmentLinks?: TurnAttachmentLink[], seq = 2): ConversationTurn {
  return { seq, speaker, body, createdAt: '2026-11-22T09:00:00Z', displayName: speaker === 'ai' ? 'Claude' : null, ...(attachmentLinks ? { attachmentLinks } : {}) }
}

/** The container's attachment window as the chips see it: every `focus` call, and whether it finds the file. */
export const focusLog = { calls: [] as Array<[string, string]>, answer: true }

export async function focusFile(flowId: string, key: string): Promise<boolean> {
  focusLog.calls.push([flowId, key])
  return focusLog.answer
}

/** The Flow's file routes: a file answers its text, the ZIP a short body. A test replaces one with `apiFake.on` again. */
export function serveFlowFiles(): void {
  focusLog.calls = []
  focusLog.answer = true
  apiFake.on('GET /api/v1/flows/:id/attachments/:key', apiFake.ok('# 설계\n<b>본문</b>'))
  apiFake.on('POST /api/v1/flows/:id/attachments-zip', apiFake.ok('zip'))
}

/** The file downloads the browser has been asked for (GET of one file), oldest first. */
export const fetchedPaths = (): string[] =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path.includes('/attachments/')).map((request) => request.path)

/** A message on its own. With `context` it gets the panel's Flow and attachment window, as the panel hands them in. */
export async function mountMessage(turn: ConversationTurn, context = true): Promise<VueWrapper> {
  const { wrapper } = await mountApp(TimelineMessage, {
    props: { turn, pending: false, failed: false },
    provide: context ? { [ATTACHMENT_LINK_CONTEXT]: { flowId: () => FLOW, focus: focusFile } } : undefined,
  })
  return wrapper
}
