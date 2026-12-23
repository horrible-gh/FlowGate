// Wire-shaped evidence delete and upload requests of one AI run, and the panel that shows them with the real server calls.
import { DOMWrapper } from '@vue/test-utils'
import { attachmentFileRequests } from '@/features/attachmentRequests/fileRequests'
import { toAttachmentActivity, toAttachmentGroups, toEvidenceDeleteActivity, toEvidenceDeleteGroups } from '@/features/conversation/chatActivityApi'
import type { ConversationActivity } from '@/features/conversation/types'
import { evidenceFileRequests } from '@/features/evidenceDeleteRequests/fileRequests'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountPanel, panelSession, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

export type Raw = Record<string, unknown>

export const REQUEST_CHAT = 'p.m.0001.0002-CH'
export const OTHER_CHAT = 'p.m.0001.0004-CH'
export const EVIDENCE_ONE = 'POST /api/v1/evidence-delete-requests/:id/decision'
export const EVIDENCE_MANY = 'POST /api/v1/evidence-delete-requests/decisions'
export const EVIDENCE_PREVIEW = 'GET /api/v1/evidence-delete-requests/:id/preview'
export const UPLOAD_ONE = 'POST /api/v1/attachment-requests/:id/decision'
export const UPLOAD_MANY = 'POST /api/v1/attachment-requests/decisions'
export const UPLOAD_PREVIEW = 'GET /api/v1/attachment-requests/:id/preview'

export const evidence = (n: number, extra: Raw = {}): Raw => ({
  request_id: `e${n}`, status: 'pending', ts_doc_id: 'ts-1', card_name: 'Login test', case_id: `C-${n}`, attempt: 1, filename: `shot-${n}.png`,
  size: 2048, preview: 'image', in_report: false, note: 'old run', provider_name: 'Claude', ai_run_id: 'run-1', ...extra,
})
export const upload = (n: number, extra: Raw = {}): Raw => ({
  request_id: `u${n}`, status: 'pending', flow_id: 'p.m.0001', target_doc_id: 'doc-1', target_title: 'Report card', filename: `file-${n}.md`,
  size: 1024, preview: 'text', note: 'weekly report', provider_name: 'Claude', ai_run_id: 'run-1', conflict: null, ...extra,
})
export const sameName = (extra: Raw = {}): Raw => ({ doc_id: 'doc-1', filename: 'file-1.md', case_only: false, size: 9, content_sha256: 'c'.repeat(64), ...extra })
export const bulkOf = (extra: Raw = {}): Raw => ({ bulk_id: 'b1', decision: 'delete', state: 'running', total: 62, processed: 23, done: 23, skipped: 0, failed: 0, ...extra })
export const times = (n: number, make: (n: number) => Raw): Raw[] => Array.from({ length: n }, (_, i) => make(i + 1))

const group = (requests: Raw[], more: Raw): Raw[] =>
  [{ id: 'run-1', run_id: 'run-1', anchor_seq: 2, anchor_position: 'after', anchor_state: 'reply', pending: 0, requests, ...more }]
export const evidences = (requests: Raw[], bulk: Raw | null = null): ConversationActivity => toEvidenceDeleteActivity(toEvidenceDeleteGroups(group(requests, { bulk }))[0]!)
export const uploads = (requests: Raw[]): ConversationActivity => toAttachmentActivity(toAttachmentGroups(group(requests, {}))[0]!)

export const REQUEST_SERVICES = { evidence: evidenceFileRequests, attachment: attachmentFileRequests }

export async function mountRequests(activities: ConversationActivity[], services: Raw = REQUEST_SERVICES): Promise<MountedPanel> {
  const panel = await mountPanel({
    chats: [
      { id: REQUEST_CHAT, title: 'Cleanup', updatedAt: '2026-10-06T09:00:00Z' },
      { id: OTHER_CHAT, title: 'Other', updatedAt: '2026-10-05T09:00:00Z' },
    ],
    turns: {
      [REQUEST_CHAT]: [conversationTurn(1, 'user', 'clean up'), conversationTurn(2, 'ai', 'asked')],
      [OTHER_CHAT]: [conversationTurn(1, 'user', 'hello')],
    },
    activities: { [REQUEST_CHAT]: activities },
  }, { fileRequestServices: services })
  await settle()
  return panel
}

/** What the server has from now on; the chat sees it with its next read. */
export function store(panel: MountedPanel, ...activities: ConversationActivity[]): void {
  panel.data.activities[REQUEST_CHAT] = activities
}
export async function serverHas(panel: MountedPanel, ...activities: ConversationActivity[]): Promise<void> {
  store(panel, ...activities)
  await panelSession(panel.wrapper).recover({ activities: true })
  await settle()
}

export const page = () => new DOMWrapper(document.body)
export const inPage = (id: string) => page().findAll(`[data-test="${id}"]`)
export const listRow = (id: string) => page().get(`[data-test="frl-row"][data-request="${id}"]`)
export const at = (scope: Pick<DOMWrapper<Element>, 'get'>, id: string) => scope.get(`[data-test="${id}"]`)
export const isLocked = (node: { attributes: (name: string) => string | undefined }) => node.attributes('disabled') !== undefined

export async function press(target: { trigger: (event: string) => Promise<void> }): Promise<void> {
  await target.trigger('click')
  await settle(2)
}
