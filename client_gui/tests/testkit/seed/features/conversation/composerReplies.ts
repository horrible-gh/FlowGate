// Server answers the chat composer reads when it mounts: the signed-in account's quick message rows and voice settings.
import { apiFake, type ReplyInput } from '@testkit/network/apiFake'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'

export interface ComposerReplies {
  /** The reply of the quick message list; given to replace the rows (for example a refusal). */
  list?: ReplyInput
}

/** A quick message in the server's row shape. */
export const wireQuickRow = (row: QuickMessage) => ({
  id: row.id,
  title: row.title,
  message: row.message,
  kind: row.kind,
  sort_order: row.sortOrder,
})

/** Registers the answers of a composer mount. A later registration of the same route wins. */
export function serveComposerReplies(rows: QuickMessage[] = [], options: ComposerReplies = {}): void {
  apiFake.on('GET /api/v1/me/quick-messages', options.list ?? apiFake.ok({ data: rows.map(wireQuickRow) }))
  apiFake.on('GET /api/v1/voice/status', apiFake.ok({ enabled: false, state: 'not_installed', can_manage: false }))
  apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ services: [] }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: {} }))
}
