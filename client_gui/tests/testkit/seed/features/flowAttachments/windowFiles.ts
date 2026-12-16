// Files and server refusals for the specs of the Flow attachment window and its host.
import type { FlowFile } from '@/features/flowAttachments/api'
import { httpError } from '@testkit/network/httpErrors'
import { flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'

const todayAt = (hour: number, minute: number): string => {
  const day = new Date()
  day.setHours(hour, minute, 0, 0)
  return day.toISOString()
}

/** An image from the chat and a note from a requirement card, both uploaded today. */
export function shotAndNotes(): FlowFile[] {
  return [
    flowFile('a', { filename: 'shot.png', display_name: 'shot.png', size: 182400, content_type: 'image/png', uploaded_at: todayAt(9, 3), source_type: 'CH', source_title: 'Chat', origin: 'ai' }),
    flowFile('b', { filename: 'notes.md', display_name: 'notes.md', size: 8400, content_type: 'text/markdown', uploaded_at: todayAt(9, 3), source_type: 'R', source_title: 'Req', origin: 'requirement' }),
  ]
}

/** Six files of different times and origins, listed by the server oldest first; k6 has no time. */
export function datedFiles(): FlowFile[] {
  const base = { filename: 'f', size: 2048, content_type: 'text/plain', source_type: 'CH', source_title: 'Chat' }
  return [
    flowFile('k1', { ...base, display_name: 'alpha.md', uploaded_at: '2026-11-01T09:00:00Z', origin: 'upload' }),
    flowFile('k2', { ...base, display_name: 'beta.png', uploaded_at: '2026-11-03T09:00:00Z', origin: 'ai' }),
    flowFile('k3', { ...base, display_name: 'gamma.txt', uploaded_at: '2026-11-02T09:00:00Z', origin: 'upload' }),
    flowFile('k4', { ...base, display_name: 'delta.md', uploaded_at: '2026-11-05T09:00:00Z', origin: 'requirement' }),
    flowFile('k5', { ...base, display_name: 'epsilon.md', uploaded_at: '2026-11-04T09:00:00Z', origin: 'ai' }),
    flowFile('k6', { ...base, display_name: 'zeta.log', uploaded_at: null, origin: 'upload' }),
  ]
}

/** Twelve files: file-0 to file-6 are named opus-*, file-7 to file-11 other-*. */
export function dozenFiles(): FlowFile[] {
  const [image] = shotAndNotes()
  return Array.from({ length: 12 }, (_, index) => ({ ...image!, key: `file-${index}`, display_name: `${index < 7 ? 'opus' : 'other'}-${index}.txt` }))
}

/** A server refusal that carries a message the window shows. */
export const refusedWith = (message: string) => httpError(409, { error: { message } })

/** The refusal of an upload whose name is already used; the window asks what to do. */
export const nameConflict = (key = 'existing', hash = 'old') =>
  httpError(409, { error: { code: 'ATTACHMENT_NAME_CONFLICT', details: { key, content_sha256: hash } } })
