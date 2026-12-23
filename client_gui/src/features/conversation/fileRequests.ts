// Pure rules of the file requests an AI run makes: test evidence to delete and attachments to upload.
import type { FileRequest, FileRequestActivity, FileRequestDecision, FileRequestKind } from './types'

export const fileRequestKind = (activity: FileRequestActivity): FileRequestKind => (activity.kind === 'attachments' ? 'attachment' : 'evidence')

/** Where the texts of a kind are. */
export const FILE_REQUEST_TEXTS: Record<FileRequestKind, string> = { evidence: 'gui.evidence_delete', attachment: 'gui.attachment_request' }

/** The name a decision has in the texts of its kind. */
export function decisionWord(kind: FileRequestKind, decision: FileRequestDecision): 'delete' | 'approve' | 'reject' {
  if (decision === 'reject') return 'reject'
  return kind === 'evidence' ? 'delete' : 'approve'
}

const STATUSES: Record<FileRequestKind, readonly string[]> = {
  evidence: ['pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed'],
  attachment: ['pending', 'approving', 'approved', 'rejected', 'expired', 'failed'],
}
export const statusKey = (kind: FileRequestKind, status: string): string => (STATUSES[kind].includes(status) ? status : 'failed')

export const isWaiting = (request: FileRequest): boolean => request.status === 'pending'
export const isCarriedOut = (request: FileRequest): boolean => request.status === 'deleting' || request.status === 'approving'
export const isAccepted = (request: FileRequest): boolean => request.status === 'deleted' || request.status === 'approved'

/** Evidence the test report uses can only be rejected; an upload needs a target. */
export const canAccept = (kind: FileRequestKind, request: FileRequest): boolean => (kind === 'evidence' ? !request.inReport : !!request.targetDocId)

/** What accepting several at once takes: an upload whose name is taken needs its own look. */
export const canAcceptInBulk = (kind: FileRequestKind, request: FileRequest): boolean => canAccept(kind, request) && !request.conflict

/** The attachment an approved upload became. */
export const isRegistered = (request: FileRequest): boolean => request.status === 'approved' && !!request.finalDocId && !!request.finalFilename

/** Whether there still is a file to preview and download. */
export function hasFile(kind: FileRequestKind, request: FileRequest): boolean {
  if (kind === 'attachment') return isWaiting(request) || isCarriedOut(request) || isRegistered(request)
  return request.status !== 'deleted' && !(request.status === 'skipped' && request.resultCode === 'evidence_not_found')
}

/** The card of the evidence, or the target of the upload. */
export const ownerName = (kind: FileRequestKind, request: FileRequest): string | null =>
  (kind === 'evidence' ? request.cardName ?? request.tsDocId : request.targetTitle ?? request.nodeKey) ?? null

/** The AI's note when every request has the same one. */
export function sharedNote(requests: readonly FileRequest[]): string | null {
  const note = requests[0]?.note ?? null
  return requests.every((request) => request.note === note) ? note : null
}

export interface FileRequestSection {
  key: string
  name: string | null
  note: string | null
  requests: FileRequest[]
}

/** The requests by card or target, in the order they were made. */
export function fileRequestSections(kind: FileRequestKind, requests: readonly FileRequest[]): FileRequestSection[] {
  const byOwner = new Map<string, FileRequest[]>()
  for (const request of requests) {
    const key = (kind === 'evidence' ? request.tsDocId : request.targetDocId) ?? ownerName(kind, request) ?? ''
    byOwner.set(key, [...(byOwner.get(key) ?? []), request])
  }
  return [...byOwner].map(([key, own]) => ({ key, name: ownerName(kind, own[0]!), note: sharedNote(own), requests: own }))
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/** The windows' kind colour. */
export const FILE_REQUEST_COLORS: Record<FileRequestKind, string> = { evidence: '#ff96a6', attachment: '#7cc0ff' }
