/**
 * the client editing session of a card document, on the pure model: CONFLICT (adopting a merged text), DETACHED and
 * UNCERTAIN (no automatic rebase and no new key for an uncertain request), structured commands, the error reading, and
 * a body that cannot be read on save keeping the draft.
 */
import { describe, expect, it } from 'vitest'
import { cardDocumentErrorOf, type CardApiError, type CardDocumentContext, type CardDocumentSnapshot } from '@/features/document'
import {
  adoptMerge,
  baseRead,
  beginLoad,
  beginSave,
  classifyFailure,
  conflictLatestRead,
  discard,
  hasUnresolvedRequest,
  hasUnsaved,
  isEditBlocked,
  newSession,
  requestOf,
  saveAnswered,
  saveFailed,
  typeDraft,
  type EditSession,
} from '@/features/document/cardEditSession'

const DOC = 'flowgate.v02.0127.0007-N'
const CTX: CardDocumentContext = { projectId: 'flowgate', flowId: 'flowgate.v02.0127', nodeKey: 'research', ownerSlot: 'instruction', openedDocId: DOC }
const snap = (revisionNo: number, content: string | null = '---\nproject: flowgate\n---\n본문', docId = DOC, bodyState = 'readable'): CardDocumentSnapshot =>
  ({ docId, revisionNo, updatedAt: 't' + revisionNo, content, bodyState, line: {} })
const api = (status: number | null, code: string | null = null, extra: Partial<CardApiError> = {}): CardApiError =>
  ({ status, code, params: {}, legacyDetail: null, network: false, ...extra })
const okBody = (docId: string, revision: number, replayed = false) =>
  ({ ok: true, server_ts: 't', doc_id: docId, revision_no: revision, updated_at: 'u', replayed, line: { slot: 'instruction' } })

function clean(revision = 5): EditSession {
  const started = beginLoad(newSession(), CTX, DOC)
  return baseRead(started.session, started.seq, snap(revision))
}
function saving(session: EditSession, key = 'key-1') {
  const started = beginSave(session, () => key)
  expect(started.request).not.toBeNull()
  return { session: started.session, request: started.request! }
}

describe('CONFLICT / DETACHED / UNCERTAIN (§3.1 rows 11~19)', () => {
  it('revision_conflict keeps draft / base / original request; latest is filled apart; no rebase', () => {
    const { session, request } = saving(typeDraft(clean(5), '내 초안'))
    const conflict = saveFailed(session, request.key, CTX, api(409, 'revision_conflict')).session
    expect(conflict.state).toBe('CONFLICT')
    expect(beginSave(conflict, () => 'k')).toMatchObject({ request: null, blocked: 'conflict' })
    const read = conflictLatestRead(conflict, snap(8, '---\nproject: flowgate\nrev: 8\n---\n최신'))
    expect(read.state).toBe('CONFLICT')
    expect(read.latest?.revisionNo).toBe(8)
    expect(read.base?.revisionNo).toBe(5)
    expect(read.draft).toBe('내 초안')
  })

  it('adopting a merged text uses the latest document frontmatter, id and revision as the new base and a new key later', () => {
    const { session, request } = saving(typeDraft(clean(5), '내 초안'))
    let conflict = saveFailed(session, request.key, CTX, api(409, 'revision_conflict')).session
    conflict = conflictLatestRead(conflict, snap(8, '---\nproject: flowgate\nrev: 8\n---\n최신'))
    const merged = adoptMerge(conflict, '병합본')
    expect(merged).toMatchObject({ state: 'DIRTY', draft: '병합본', pending: null })
    expect(merged.base).toMatchObject({ docId: DOC, revisionNo: 8, frontmatter: '---\nproject: flowgate\nrev: 8\n---', body: '최신' })
    expect(beginSave(merged, () => 'n').request).toMatchObject({ expectedRevision: 8, key: 'n', text: '---\nproject: flowgate\nrev: 8\n---\n병합본' })
  })

  it('adopting is refused without a readable latest of the same document', () => {
    const { session, request } = saving(typeDraft(clean(5), 'x'))
    const conflict = saveFailed(session, request.key, CTX, api(409, 'revision_conflict')).session
    expect(adoptMerge(conflict, 'm')).toBe(conflict)
    const other = conflictLatestRead(conflict, snap(8, 'z', 'flowgate.v02.0127.0099-N'))
    expect(adoptMerge(other, 'm')).toBe(other)
  })

  it('slot_document_changed / no_document are DETACHED: the original is kept, nothing is saved to another document', () => {
    for (const code of ['slot_document_changed', 'no_document']) {
      const { session, request } = saving(typeDraft(clean(5), '원문'))
      const detached = saveFailed(session, request.key, CTX, api(409, code)).session
      expect(detached.state).toBe('DETACHED')
      expect(detached.draft).toBe('원문')
      expect(beginSave(detached, () => 'k').blocked).toBe('detached')
    }
  })

  it('network / 500 / unregistered answers are UNCERTAIN and only the same request is resent, never a new key', () => {
    for (const error of [api(null, null, { network: true }), api(500, 'internal_error'), api(418, 'brand_new_code')]) {
      const { session, request } = saving(typeDraft(clean(5), '초안'))
      const uncertain = saveFailed(session, request.key, CTX, error).session
      expect(uncertain.state).toBe('UNCERTAIN')
      expect(hasUnresolvedRequest(uncertain)).toBe(true)
      expect(hasUnsaved(uncertain)).toBe(true)
      const typed = typeDraft(uncertain, '초안을 또 고침')
      const again = beginSave(typed, () => 'must-not-be-used')
      expect(again.request).toMatchObject({ key: request.key, text: request.text, body: '초안', expectedRevision: 5, status: 'INFLIGHT' })
    }
  })

  it('an explicit discard returns to VIEW and drops everything', () => {
    const { session } = saving(typeDraft(clean(5), 'x'))
    const view = discard(session)
    expect(view).toMatchObject({ state: 'VIEW', base: null, pending: null, draft: '' })
    expect(view.readSequence).toBeGreaterThan(session.readSequence)
  })
})

describe('structured commands and the unknown N+1 body', () => {
  it('a structured ACK moves the base to N+1 without inventing the full text; a raw save then needs its own snapshot', () => {
    const command = { kind: 'ts_brief', text: '새 지시' } as const
    const started = beginSave(typeDraft(clean(5), '본문'), () => 'cmd-key', command)
    expect(started.request).toMatchObject({ command, text: '', expectedRevision: 5 })
    expect(requestOf(started.request!)).toEqual({ expectedDocId: DOC, expectedRevision: 5, idempotencyKey: 'cmd-key', command })
    const outcome = saveAnswered(started.session, 'cmd-key', CTX, okBody(DOC, 6))
    expect(outcome.session.base).toMatchObject({ docId: DOC, revisionNo: 6, body: null })
    expect(beginSave(outcome.session, () => 'raw-key')).toMatchObject({ request: null, blocked: 'base_snapshot_required' })
    expect(beginSave(outcome.session, () => 'next-cmd', command).request).toMatchObject({ expectedRevision: 6, key: 'next-cmd' })
  })
})

describe('error reading (§2.13)', () => {
  it('reads v2 error.code / params and the v1 detail string', () => {
    const v2 = cardDocumentErrorOf({ isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'revision_conflict', params: { doc_id: DOC } } } } })
    expect(v2).toMatchObject({ status: 409, code: 'revision_conflict', params: { doc_id: DOC }, network: false })
    const v1 = cardDocumentErrorOf({ isAxiosError: true, response: { status: 409, data: { detail: 'card_document_edit_required' } } })
    expect(v1.legacyDetail).toBe('card_document_edit_required')
    const down = cardDocumentErrorOf({ isAxiosError: true })
    expect(down.network).toBe(true)
  })

  it('the v1 pointer is shown and rejected (no retry through v1); other 409 / 422 are not collapsed', () => {
    const v1 = classifyFailure(api(409, null, { legacyDetail: 'card_document_edit_required' }))
    expect(v1).toMatchObject({ kind: 'rejected', errorKey: 'card_document_edit_required' })
    expect(classifyFailure(api(409, 'revision_conflict')).errorKey).toBe('revision_conflict')
    expect(classifyFailure(api(422, 'not_editable', { params: { reason: 'final_approved' } })).errorKey).toBe('not_editable_final_approved')
    expect(classifyFailure(api(422, 'invalid_content')).errorKey).toBe('invalid_content')
  })
})

describe('body_unreadable on a save keeps the draft (review fix)', () => {
  const unreadable = () => saveFailed(saving(typeDraft(clean(5), 'unsaved')).session, 'key-1', CTX, api(422, 'not_editable', { params: { reason: 'body_unreadable' } })).session

  it('the blocked editor still holds the draft and the rejected request: discard protection stays', () => {
    const session = unreadable()
    expect(session).toMatchObject({ state: 'BLOCKED', draft: 'unsaved', blockReason: 'body_unreadable' })
    expect(session.pending?.status).toBe('REJECTED')
    expect(isEditBlocked(session)).toBe(true)
    expect(hasUnsaved(session)).toBe(true)
  })

  it('an initial read that failed holds nothing: no discard question', () => {
    const started = beginLoad(newSession(), CTX, DOC)
    const blocked = baseRead(started.session, started.seq, snap(5, null, DOC, 'file_path_missing'))
    expect(blocked.state).toBe('BLOCKED')
    expect(isEditBlocked(blocked)).toBe(false)
    expect(hasUnsaved(blocked)).toBe(false)
  })

  it('a later recovery read is kept as latest only; the draft stays until the user adopts the latest explicitly', () => {
    const read = conflictLatestRead(unreadable(), snap(7, '---\nproject: flowgate\nrev: 7\n---\n복구된 본문'))
    expect(read).toMatchObject({ state: 'BLOCKED', draft: 'unsaved' })
    expect(read.base?.revisionNo).toBe(5)
    expect(read.latest?.revisionNo).toBe(7)
    const adopted = adoptMerge(read, 'unsaved')
    expect(adopted).toMatchObject({ state: 'DIRTY', draft: 'unsaved', pending: null })
    expect(adopted.base).toMatchObject({ revisionNo: 7, frontmatter: '---\nproject: flowgate\nrev: 7\n---' })
  })
})
