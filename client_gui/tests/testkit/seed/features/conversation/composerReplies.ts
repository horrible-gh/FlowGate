// Server answers the chat composer reads when it mounts: its quick message rows, the project capability block and voice settings.
import { apiFake, type ReplyInput } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'

export interface ComposerReplies {
  /** The reply of the quick message list; given to replace the rows (for example a refusal). */
  list?: ReplyInput
  /** Whether the person may add, edit and delete quick messages (project.settings.edit). Default false. */
  canEdit?: boolean
}

/** A quick message in the server's row shape. */
export const wireQuickRow = (row: QuickMessage) => ({
  id: row.id,
  doc_type: '*',
  usage: 'chat',
  title: row.title,
  message: row.message,
  kind: row.kind,
  sort_order: row.sortOrder,
})

/** Registers the answers of a composer mount for the project 'p'. A later registration of the same route wins. */
export function serveComposerReplies(rows: QuickMessage[] = [], options: ComposerReplies = {}): void {
  const canEdit = options.canEdit === true
  apiFake.on('GET /api/v1/projects/:id/messages', options.list ?? apiFake.ok({ data: rows.map(wireQuickRow) }))
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({
    capabilities: canEdit
      ? wireBlock(PROJECT_ACTIONS, 'role_developer')
      : wireBlock(PROJECT_ACTIONS, 'role_viewer', { 'project.settings.edit': { reason: 'role_limit' } }),
  }))
  apiFake.on('GET /api/v1/voice/status', apiFake.ok({ enabled: false, state: 'not_installed', can_manage: false }))
  apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ services: [] }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: {} }))
}
