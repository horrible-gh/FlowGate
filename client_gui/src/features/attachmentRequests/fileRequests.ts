// The server calls of the AI upload requests as the chat's request line and windows use them.
import type { FileRequest, FileRequestService } from '@/features/conversation'
import {
  attachmentRequestApprove, attachmentRequestContent, attachmentRequestDecideMany, attachmentRequestPreview, attachmentRequestReject,
  attachmentRequestsErrorOf,
} from '@/features/document/api/attachmentRequests'
import { focusAttachment } from '@/features/flowAttachments/focus'
import { attachmentFileKey, registeredFileContent, registeredFilePreview } from './registeredFile'

/** The attachment an approved request became: its staged copy is gone then. */
const registeredOf = (request: FileRequest) =>
  (request.status === 'approved' && request.finalDocId && request.finalFilename ? { docId: request.finalDocId, name: request.finalFilename } : null)

export const attachmentFileRequests: FileRequestService = {
  async decide(request, decision, approval) {
    if (decision === 'reject') return attachmentRequestReject(request.id)
    return attachmentRequestApprove(request.id, {
      expectedDocId: approval?.expectedDocId ?? request.targetDocId ?? '',
      conflict: approval?.conflict ?? 'keep_both',
      expectedExistingSha256: approval?.existingSha256 ?? null,
    })
  },
  async decideMany(decision, requests) {
    const { results, skipped, failed } = await attachmentRequestDecideMany(
      decision === 'accept' ? 'approve' : 'reject',
      requests.map(({ id, targetDocId }) => ({ id, expectedDocId: targetDocId ?? null })),
    )
    return { left: { skipped, failed }, decided: results.flatMap(({ request }) => request ?? []) }
  },
  async preview(request) {
    const file = registeredOf(request)
    const read = file ? await registeredFilePreview(file.docId, file.name, request.preview) : await attachmentRequestPreview(request.id)
    if (read.kind === 'image') return { kind: 'image', image: file ? await registeredFileContent(file.docId, file.name) : await attachmentRequestContent(request.id, true) }
    return read.kind === 'text' ? { kind: 'text', text: read.content ?? '', truncated: read.truncated } : { kind: 'binary' }
  },
  async download(request) {
    const file = registeredOf(request)
    return file
      ? { blob: await registeredFileContent(file.docId, file.name), name: file.name }
      : { blob: await attachmentRequestContent(request.id), name: request.filename }
  },
  refusalOf(error) {
    const { kind, currentDocId, currentTitle } = attachmentRequestsErrorOf(error)
    return { code: kind, target: kind === 'target_changed' && currentDocId ? { docId: currentDocId, title: currentTitle } : null }
  },
  showFile(request) {
    const file = registeredOf(request)
    if (file && request.flowId) void focusAttachment(request.flowId, attachmentFileKey(file.docId, file.name))
  },
}
