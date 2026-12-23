import { describe, expect, it } from 'vitest'
import type { ConversationActivity } from '@/features/conversation/types'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { networkError, serverError } from '@testkit/network/httpErrors'
import { callsOf, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import {
  bulkOf, evidence, EVIDENCE_MANY, EVIDENCE_ONE, evidences, inPage, isLocked, mountRequests, press, sameName, serverHas, store, times, upload,
  UPLOAD_MANY, UPLOAD_ONE, uploads, type Raw,
} from '@testkit/seed/features/conversation/fileRequests'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const texts = (panel: MountedPanel, id: string) => panel.findAll(id).map((node) => node.text())
const sent = (path: string) => apiFake.requests.filter((request) => request.method === 'POST' && request.path.startsWith(path)).map((request) => request.body)
const items = (...ids: string[]) => ids.map((id) => ({ request_id: id }))

describe('the line of the file requests of one AI run', () => {
  it('is one line per kind while requests wait, with the decisions for all of them', async () => {
    const panel = await mountRequests([evidences(times(62, evidence)), uploads(times(8, upload))])
    expect(panel.findAll('tl-file-requests').map((line) => [line.attributes('data-kind'), line.attributes('data-state')])).toEqual([
      ['attachment', 'waiting'], ['evidence', 'waiting'],
    ])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['첨부 승인 대기 · 8건', '증빙 삭제 대기 · 62건'])
    expect(texts(panel, 'fr-reject')).toEqual(['전체 반려 (8)', '전체 거절 (62)'])
    expect(texts(panel, 'fr-accept')).toEqual(['전체 승인 (8)', '전체 삭제 (62)'])
    expect(texts(panel, 'tl-file-requests-note')).toEqual(['AI 메모: weekly report', 'AI 메모: old run'])
    expect(panel.wrapper.text()).not.toContain('shot-1.png')
    expect(panel.find('tl-file-requests-open').attributes()).toMatchObject({ 'aria-label': '첨부 승인 목록 열기', title: '첨부 승인 목록 열기' })
  })

  it('names the file of a single request, without counts', async () => {
    const panel = await mountRequests([evidences([evidence(1)]), uploads([upload(1)])])
    expect(texts(panel, 'tl-file-requests-name')).toEqual(['file-1.md', 'shot-1.png'])
    expect(texts(panel, 'fr-reject')).toEqual(['반려', '거절'])
    expect(texts(panel, 'fr-accept')).toEqual(['승인', '삭제'])
  })

  it('downloads the file of a single request while it waits and once it is attached', async () => {
    fakeClock()
    const { downloads } = downloadCapture()
    apiFake.on('GET /api/v1/attachment-requests/:id/content', apiFake.ok('bytes'))
    apiFake.on('GET /api/v1/documents/:id/attachments/:name', apiFake.ok('bytes'))
    const panel = await mountRequests([uploads([upload(1)])])
    expect(panel.find('tl-file-requests-download').attributes()).toMatchObject({ 'aria-label': 'file-1.md 다운로드', title: 'file-1.md 다운로드' })
    await press(panel.find('tl-file-requests-download'))
    await serverHas(panel, uploads([upload(1, { status: 'approved', final_doc_id: 'doc-1', final_filename: 'file-1 (2).md' })]))
    await press(panel.find('tl-file-requests-download'))
    expect(downloads.map(({ filename }) => filename)).toEqual(['file-1.md', 'file-1 (2).md'])
  })

  it('offers no download for several requests, nor for a file that is gone', async () => {
    const panel = await mountRequests([evidences([evidence(1, { status: 'deleted' })]), uploads(times(2, upload))])
    expect(panel.findAll('tl-file-requests-open')).toHaveLength(2)
    expect(panel.findAll('tl-file-requests-download')).toHaveLength(0)
  })

  it('fetches a file once at a time and says when it could not, until the next try', async () => {
    fakeClock()
    const { downloads } = downloadCapture()
    const held = apiFake.hold()
    const contents = apiFake.on('GET /api/v1/evidence-delete-requests/:id/content', held.reply, apiFake.ok('bytes'))
    const panel = await mountRequests([evidences([evidence(1)])])
    await press(panel.find('tl-file-requests-download'))
    expect(isLocked(panel.find('tl-file-requests-download'))).toBe(true)
    expect(isLocked(panel.find('fr-accept'))).toBe(false)
    held.release(serverError())
    await settle(2)
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['서버에서 처리하지 못했습니다.'])
    await press(panel.find('tl-file-requests-download'))
    expect(texts(panel, 'tl-file-requests-message')).toEqual([])
    expect(contents.requests).toHaveLength(2)
    expect(downloads.map(({ filename }) => filename)).toEqual(['shot-1.png'])
  })

  it('leaves notes that differ to the list', async () => {
    const panel = await mountRequests([evidences([evidence(1), evidence(2, { note: 'other' })])])
    expect(panel.find('tl-file-requests-note').exists()).toBe(false)
  })

  it('counts the outcomes once everything is decided', async () => {
    const statuses = ['deleted', 'deleted', 'rejected', 'skipped', 'expired', 'failed']
    const panel = await mountRequests([
      evidences(statuses.map((status, i) => evidence(i + 1, { status }))),
      uploads(['approved', 'rejected', 'expired', 'failed'].map((status, i) => upload(i + 1, { status }))),
    ])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['파일 1건 첨부', '증빙 2건 삭제'])
    expect(texts(panel, 'tl-file-requests-tag')).toEqual(['반려 1', '보관 기간 만료 1', '실패 1', '거절 1', '건너뜀 1', '보관 기간 만료 1', '실패 1'])
    expect(panel.find('tl-file-requests-approval').exists()).toBe(false)
  })

  it('shows the progress the server gives, and none where it gives none', async () => {
    const panel = await mountRequests([evidences(times(62, evidence), bulkOf()), uploads([upload(1, { status: 'approving' })])])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['첨부 처리 중', '증빙 삭제 중 · 23/62'])
    expect(panel.find('tl-file-requests-approval').exists()).toBe(false)
    await serverHas(panel, evidences(times(62, evidence), bulkOf({ decision: 'reject', processed: 24 })))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['거절 중 · 24/62'])
    await serverHas(panel, evidences([evidence(1, { status: 'deleting' })]))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 삭제 중'])
    await serverHas(panel, evidences([evidence(1, { status: 'deleting' }), evidence(2)]))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 삭제 대기 · 1건'])
  })

  it('reads the chat again every five seconds while the server carries out a bulk call', async () => {
    const clock = fakeClock()
    const panel = await mountRequests([evidences(times(3, evidence), bulkOf())])
    const reads = () => callsOf(panel.calls, 'listActivities').length
    const before = reads()
    store(panel, evidences(times(3, (n) => evidence(n, { status: 'deleted' })), bulkOf({ state: 'finished' })))
    await clock.advance(5000)
    await settle()
    expect(reads()).toBe(before + 1)
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 3건 삭제'])
    await clock.advance(15000)
    expect(reads()).toBe(before + 1)
  })
})

describe('deciding from the line', () => {
  it('deletes only after the question, ignores a second click on it, and leaves out what came later', async () => {
    const clock = fakeClock()
    apiFake.on(EVIDENCE_MANY, apiFake.ok({ ok: true, bulk: bulkOf({ total: 2, processed: 0, done: 0 }) }, 202))
    const panel = await mountRequests([evidences(times(2, evidence))])
    await press(panel.find('fr-accept'))
    expect(panel.find('fr-question').text()).toContain('2건을 지울까요?')
    expect(isLocked(panel.find('fr-question-yes'))).toBe(true)
    await press(panel.find('fr-question-yes'))
    expect(sent('/api/v1/evidence')).toEqual([])

    await serverHas(panel, evidences(times(3, evidence)))
    expect(panel.find('fr-question').text()).toContain('2건을 지울까요?')
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    expect(sent('/api/v1/evidence')).toEqual([{ decision: 'delete', items: items('e1', 'e2') }])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 삭제 중 · 0/2'])
  })

  it('asks before deleting a single file too, and rejects without asking', async () => {
    const clock = fakeClock()
    const panel = await mountRequests([evidences([evidence(1)])])
    await press(panel.find('fr-accept'))
    expect(panel.find('fr-question').text()).toContain('이 파일을 지울까요?')
    await clock.advance(400)
    await press(panel.find('fr-question-no'))
    apiFake.on(EVIDENCE_ONE, () => {
      store(panel, evidences([evidence(1, { status: 'rejected' })]))
      return apiFake.ok({ ok: true, request: evidence(1, { status: 'rejected' }) })
    })
    await press(panel.find('fr-reject'))
    expect(sent('/api/v1/evidence')).toEqual([{ decision: 'reject' }])
    expect(texts(panel, 'tl-file-requests-tag')).toEqual(['거절 1'])
  })

  it('leaves evidence of the report out of deleting, not out of rejecting', async () => {
    const clock = fakeClock()
    apiFake.on(EVIDENCE_MANY, apiFake.ok({ ok: true, bulk: null }, 202))
    const panel = await mountRequests([evidences([evidence(1, { in_report: true }), evidence(2), evidence(3)])])
    expect(texts(panel, 'fr-accept')).toEqual(['전체 삭제 (2)'])
    expect(texts(panel, 'tl-file-requests-warning')).toEqual(['레포트에 쓰인 1건 제외'])
    await press(panel.find('fr-accept'))
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    await press(panel.find('fr-reject'))
    expect(sent('/api/v1/evidence')).toEqual([{ decision: 'delete', items: items('e2', 'e3') }, { decision: 'reject', items: items('e1', 'e2', 'e3') }])
    await serverHas(panel, evidences([evidence(1, { in_report: true })]))
    expect(isLocked(panel.find('fr-accept'))).toBe(true)
    expect(panel.find('fr-accept').attributes('title')).toBe('레포트에 쓰인 파일은 지울 수 없습니다')
    expect(isLocked(panel.find('fr-reject'))).toBe(false)
  })

  it('approves uploads without asking, keeping a taken name and a missing target for their own look', async () => {
    const approved = times(4, upload).slice(2).map((row) => ({ request_id: row.request_id, outcome: 'done', request: { ...row, status: 'approved' } }))
    const waiting = [upload(1, { conflict: sameName() }), upload(2, { target_doc_id: null })]
    const panel = await mountRequests([uploads([...waiting, upload(3), upload(4)])])
    apiFake.on(UPLOAD_MANY, () => {
      store(panel, uploads([...waiting, ...approved.map(({ request }) => request as Raw)]))
      return apiFake.ok({ ok: true, results: approved })
    })
    expect(texts(panel, 'fr-accept')).toEqual(['전체 승인 (2)'])
    expect(texts(panel, 'tl-file-requests-warning')).toEqual(['같은 이름 2건 제외'])
    await press(panel.find('fr-accept'))
    expect(sent('/api/v1/attachment')).toEqual([
      { decision: 'approve', items: [{ request_id: 'u3', expected_doc_id: 'doc-1' }, { request_id: 'u4', expected_doc_id: 'doc-1' }] },
    ])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['첨부 승인 대기 · 2건'])
  })

  it('keeps a bulk button a bulk call when only one request is left to accept', async () => {
    const clock = fakeClock()
    apiFake.on(EVIDENCE_MANY, apiFake.ok({ ok: true, bulk: bulkOf({ total: 1, processed: 0, done: 0 }) }, 202))
    apiFake.on(UPLOAD_MANY, apiFake.ok({ ok: true, results: [{ request_id: 'u2', outcome: 'skipped' }] }))
    const panel = await mountRequests([evidences([evidence(1, { in_report: true }), evidence(2)]), uploads([upload(1, { conflict: sameName() }), upload(2)])])
    await press(panel.findAll('fr-accept')[0]!)
    expect(sent('/api/v1/attachment-requests/decisions')).toEqual([{ decision: 'approve', items: [{ request_id: 'u2', expected_doc_id: 'doc-1' }] }])
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['1건은 개별 확인 필요'])
    await press(panel.findAll('fr-accept')[1]!)
    expect(panel.find('fr-question').text()).toContain('1건을 지울까요?')
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    expect(sent('/api/v1/evidence-delete-requests/decisions')).toEqual([{ decision: 'delete', items: items('e2') }])
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['첨부 승인 대기 · 2건', '증빙 삭제 중 · 0/1'])
  })

  it('offers no second decision when the server had carried a bulk call out before it answered', async () => {
    const clock = fakeClock()
    const read = deferred<ConversationActivity[]>()
    const finished = bulkOf({ total: 2, processed: 2, done: 2, state: 'finished' })
    apiFake.on(EVIDENCE_MANY, apiFake.ok({ ok: true, bulk: finished }, 202))
    const panel = await mountRequests([evidences(times(2, evidence))])
    panel.once('listActivities', () => read.promise)
    await press(panel.find('fr-accept'))
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 삭제 중'])
    expect(panel.find('tl-file-requests-approval').exists()).toBe(false)
    read.resolve([evidences(times(2, (n) => evidence(n, { status: 'deleted' })), finished)])
    await settle()
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 2건 삭제'])
  })

  it('asks before rejecting several uploads, not one', async () => {
    const clock = fakeClock()
    const rejected = times(2, (n) => upload(n, { status: 'rejected' }))
    const panel = await mountRequests([uploads(times(2, upload))])
    apiFake.on(UPLOAD_MANY, () => {
      store(panel, uploads([upload(3)]))
      return apiFake.ok({ ok: true, results: rejected.map((request) => ({ request_id: request.request_id, outcome: 'done', request })) })
    })
    apiFake.on(UPLOAD_ONE, apiFake.ok({ ok: true, request: upload(3, { status: 'rejected' }) }))
    await press(panel.find('fr-reject'))
    expect(panel.find('fr-question').text()).toContain('2건을 반려할까요?')
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    await press(panel.find('fr-reject'))
    expect(sent('/api/v1/attachment')).toEqual([{ decision: 'reject', items: items('u1', 'u2') }, { decision: 'reject' }])
  })

  it('opens the detail window for a single upload whose name is taken', async () => {
    apiFake.on('GET /api/v1/attachment-requests/:id/preview', apiFake.ok({ kind: 'text', content: 'hello' }))
    const panel = await mountRequests([uploads([upload(1, { conflict: sameName() })])])
    expect(texts(panel, 'tl-file-requests-warning')).toEqual(['같은 이름 있음'])
    await press(panel.find('fr-accept'))
    expect(inPage('frw')).toHaveLength(1)
    expect(sent('/api/v1/attachment')).toEqual([])
  })
})

describe('what a call left open', () => {
  it('says a lost delete answer is unknown and lets the next read settle it', async () => {
    const clock = fakeClock()
    apiFake.on(EVIDENCE_MANY, networkError())
    const old = bulkOf({ bulk_id: 'b0', state: 'finished' })
    const panel = await mountRequests([evidences(times(2, evidence), old)])
    await press(panel.find('fr-accept'))
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['처리 결과를 확인하지 못했습니다. 목록을 다시 확인해 주세요.'])
    await press(panel.find('tl-file-requests-open'))
    expect(inPage('frl-message')).toHaveLength(1)
    await serverHas(panel, evidences(times(2, (n) => evidence(n, { status: 'deleted' })), bulkOf({ total: 2, processed: 2, done: 2, state: 'finished' })))
    expect(inPage('tl-file-requests-message').length + inPage('frl-message').length).toBe(0)
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 2건 삭제'])
  })

  it('counts the failures of a finished bulk delete while the server still recovers their requests', async () => {
    const rows = (status: string) => [evidence(1, { status: 'deleted' }), evidence(2, { status })]
    const finished = bulkOf({ total: 2, processed: 2, done: 1, failed: 1, state: 'finished' })
    const panel = await mountRequests([evidences(rows('deleting'), finished)])
    await press(panel.find('tl-file-requests-open'))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 삭제 중'])
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['1건 실패'])
    expect(inPage('frl-message').map((node) => node.text())).toEqual(['1건 실패'])
    expect(inPage('frl-status').map((node) => node.text())).toEqual(['삭제됨', '처리 중'])
    await serverHas(panel, evidences(rows('deleted'), finished))
    expect(texts(panel, 'tl-file-requests-text')).toEqual(['증빙 2건 삭제'])
    expect(inPage('tl-file-requests-message').length + inPage('frl-message').length).toBe(0)
  })

  it('counts the uploads that need a look and the ones that failed', async () => {
    const panel = await mountRequests([uploads(times(3, upload))])
    apiFake.on(UPLOAD_MANY, apiFake.ok({ ok: true, results: [{ request_id: 'u1', outcome: 'skipped' }, { request_id: 'u2', outcome: 'failed' }] }), serverError())
    await press(panel.find('fr-accept'))
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['1건은 개별 확인 필요 · 1건 실패'])
    await press(panel.find('fr-accept'))
    expect(texts(panel, 'tl-file-requests-message')).toEqual(['처리 결과를 확인하지 못했습니다. 목록을 다시 확인해 주세요.'])
  })
})
