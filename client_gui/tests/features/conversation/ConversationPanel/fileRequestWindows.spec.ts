import { describe, expect, it } from 'vitest'
import type { ConversationActivity } from '@/features/conversation/types'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { conflict, httpError, serverError } from '@testkit/network/httpErrors'
import { panelSession, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import {
  at, bulkOf, evidence, EVIDENCE_MANY, EVIDENCE_ONE, EVIDENCE_PREVIEW, evidences, inPage, isLocked, listRow, mountRequests, OTHER_CHAT, page, press,
  REQUEST_SERVICES, sameName, serverHas, store, times, upload, UPLOAD_MANY, UPLOAD_ONE, UPLOAD_PREVIEW, uploads,
} from '@testkit/seed/features/conversation/fileRequests'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const openList = (panel: MountedPanel) => press(panel.find('tl-file-requests-open'))
const openDetail = (id: string) => press(at(listRow(id), 'frl-detail'))
const decisions = () => apiFake.requests.filter((request) => request.method === 'POST')
const list = () => inPage('frl')[0]!
const detail = () => inPage('frw')[0]!
const everyDecision = () => page().findAll('[data-test="fr-accept"], [data-test="fr-reject"], [data-test="frl-accept"], [data-test="frl-reject"], [data-test="frl-select"], [data-test="frl-all"]')
const servePreviews = () => {
  apiFake.on(EVIDENCE_PREVIEW, apiFake.ok({ kind: 'text', text: 'log line' }))
  apiFake.on(UPLOAD_PREVIEW, apiFake.ok({ kind: 'text', content: 'hello', truncated: false }))
}

describe('the list window of the file requests', () => {
  it('groups the files by card, each with its case, size, document button and decisions or outcome', async () => {
    const panel = await mountRequests([evidences([evidence(1), evidence(2, { ts_doc_id: 'ts-2', card_name: 'Pay test', in_report: true }), evidence(3, { status: 'rejected', note: 'other' })])])
    await openList(panel)
    expect(list().attributes('aria-label')).toBe('증빙 삭제 목록 · 3건')
    expect(inPage('frl-owner').map((node) => node.text())).toEqual(['Login test', 'Pay test'])
    expect(inPage('frl-note').map((node) => node.text())).toEqual(['AI 메모: old run'])
    expect(['frl-name', 'frl-case', 'frl-size'].map((id) => at(listRow('e1'), id).text())).toEqual(['shot-1.png', 'C-1', '2.0 KB'])
    expect(at(listRow('e1'), 'frl-detail').attributes()).toMatchObject({ 'aria-label': 'shot-1.png 내역 열기', title: 'shot-1.png 내역 열기' })
    expect(at(listRow('e2'), 'frl-tag').text()).toBe('레포트에 쓰임')
    expect(isLocked(at(listRow('e2'), 'frl-accept'))).toBe(true)
    expect(isLocked(at(listRow('e2'), 'frl-reject'))).toBe(false)
    expect(at(listRow('e3'), 'frl-status').text()).toBe('거절됨')
    expect(listRow('e3').find('button[data-test="frl-reject"]').exists()).toBe(false)
  })

  it('downloads each file that is still there from its row', async () => {
    fakeClock()
    const { downloads } = downloadCapture()
    const contents = apiFake.on('GET /api/v1/evidence-delete-requests/:id/content', apiFake.ok('bytes'))
    const panel = await mountRequests([evidences([evidence(1), evidence(2, { status: 'deleted' }), evidence(3, { status: 'rejected' })])])
    await openList(panel)
    const button = (id: string) => listRow(id).find('[data-test="frl-download"]')
    expect(['e1', 'e2', 'e3'].map((id) => button(id).exists())).toEqual([true, false, true])
    expect(button('e3').attributes()).toMatchObject({ 'aria-label': 'shot-3.png 다운로드', title: 'shot-3.png 다운로드' })
    await press(button('e3'))
    await press(button('e1'))
    expect(downloads.map(({ filename }) => filename)).toEqual(['shot-3.png', 'shot-1.png'])
    expect(contents.requests).toHaveLength(2)
    expect(inPage('frw')).toHaveLength(0)
  })

  it('decides the ticked files only, after asking in the list', async () => {
    const clock = fakeClock()
    const panel = await mountRequests([evidences(times(3, evidence))])
    apiFake.on(EVIDENCE_MANY, () => {
      store(panel, evidences([evidence(1, { status: 'deleted' }), evidence(2), evidence(3, { status: 'deleted' })], bulkOf({ state: 'finished' })))
      return apiFake.ok({ ok: true, bulk: bulkOf() }, 202)
    })
    await openList(panel)
    await at(list(), 'frl-all').setValue(true)
    expect(at(list(), 'fr-accept').text()).toBe('선택 삭제 (3)')
    await at(listRow('e2'), 'frl-select').setValue(false)
    expect(at(list(), 'fr-accept').text()).toBe('선택 삭제 (2)')
    await press(at(list(), 'fr-accept'))
    expect(inPage('fr-question')).toHaveLength(1)
    expect(at(list(), 'fr-question').text()).toContain('2건을 지울까요?')
    await clock.advance(400)
    await press(at(list(), 'fr-question-yes'))
    expect(decisions().map((request) => request.body)).toEqual([{ decision: 'delete', items: [{ request_id: 'e1' }, { request_id: 'e3' }] }])
    expect(inPage('frl-status').map((node) => node.text())).toEqual(['삭제됨', '삭제됨'])
  })

  it('sends one ticked file as a bulk call too', async () => {
    const clock = fakeClock()
    apiFake.on(UPLOAD_MANY, apiFake.ok({ ok: true, results: [{ request_id: 'u2', outcome: 'skipped' }] }))
    apiFake.on(EVIDENCE_MANY, apiFake.ok({ ok: true, bulk: bulkOf({ total: 1, processed: 0, done: 0 }) }, 202))
    const panel = await mountRequests([evidences(times(2, evidence)), uploads(times(2, upload))])
    await openList(panel)
    await at(listRow('u2'), 'frl-select').setValue(true)
    await press(at(list(), 'fr-accept'))
    expect(at(list(), 'frl-message').text()).toBe('1건은 개별 확인 필요')
    await press(panel.findAll('tl-file-requests-open')[1]!)
    await at(listRow('e1'), 'frl-select').setValue(true)
    await press(at(list(), 'fr-accept'))
    await clock.advance(400)
    await press(at(list(), 'fr-question-yes'))
    expect(at(list(), 'frl-progress').text()).toBe('삭제 중 0/1')
    expect(decisions().map((request) => [request.path, request.body])).toEqual([
      ['/api/v1/attachment-requests/decisions', { decision: 'approve', items: [{ request_id: 'u2', expected_doc_id: 'doc-1' }] }],
      ['/api/v1/evidence-delete-requests/decisions', { decision: 'delete', items: [{ request_id: 'e1' }] }],
    ])
  })

  it('asks for one file in the detail window, whose row it marks', async () => {
    servePreviews()
    const panel = await mountRequests([evidences(times(2, evidence))])
    await openList(panel)
    await press(at(listRow('e2'), 'frl-accept'))
    expect(at(detail(), 'fr-question').text()).toContain('이 파일을 지울까요?')
    expect(listRow('e2').attributes('aria-current')).toBe('true')
    expect(decisions()).toEqual([])
  })

  it('goes to an approved file in the attachment window from its name', async () => {
    const shown: string[] = []
    const attachment = { ...REQUEST_SERVICES.attachment, showFile: (request: { id: string }) => { shown.push(request.id) } }
    const panel = await mountRequests([uploads([upload(1, { status: 'approved', final_doc_id: 'doc-1', final_filename: 'file-1 (2).md' }), upload(2)])], { attachment })
    await openList(panel)
    expect(at(listRow('u1'), 'frl-name').attributes('title')).toBe('첨부파일 창에서 보기: file-1 (2).md')
    await press(at(listRow('u1'), 'frl-name'))
    await press(at(listRow('u2'), 'frl-name'))
    expect(shown).toEqual(['u1'])
  })

  it('opens again from a minimized window and closes with the detail when another chat opens', async () => {
    servePreviews()
    const panel = await mountRequests([evidences(times(2, evidence)), uploads(times(2, upload))])
    await openList(panel)
    expect(inPage('frl-owner').map((node) => node.text())).toEqual(['Report card'])
    await openDetail('u1')
    await press(page().get('[data-modeless-action="minimize"]'))
    await press(panel.findAll('tl-file-requests-open')[1]!)
    expect(page().find('[data-modeless-action="restore"]').exists()).toBe(false)
    expect(inPage('frl-owner').map((node) => node.text())).toEqual(['Login test'])
    expect(inPage('frl').length + inPage('frw').length).toBe(2)
    await panelSession(panel.wrapper).selectChat(OTHER_CHAT)
    await settle()
    expect(inPage('frl').length + inPage('frw').length).toBe(0)
  })
})

describe('one state for the line and both windows', () => {
  it('locks every decision while one place asks or a call is on its way, not the preview and the download', async () => {
    servePreviews()
    const clock = fakeClock()
    const held = apiFake.hold()
    apiFake.on(EVIDENCE_MANY, held.reply)
    const panel = await mountRequests([evidences(times(3, evidence))])
    await openList(panel)
    await openDetail('e1')
    expect(everyDecision().every((node) => !isLocked(node))).toBe(true)
    await press(panel.find('fr-accept'))
    expect(everyDecision().length).toBeGreaterThan(10)
    expect(everyDecision().every(isLocked)).toBe(true)
    await clock.advance(400)
    await press(panel.find('fr-question-yes'))
    expect(panel.find('tl-file-requests-text').text()).toBe('증빙 삭제 중')
    expect(at(list(), 'frl-progress').text()).toBe('증빙 삭제 중')
    expect(everyDecision().length).toBeGreaterThan(6)
    expect(everyDecision().every(isLocked)).toBe(true)
    expect([...inPage('frw-download'), ...inPage('frl-download')].map(isLocked)).toEqual([false, false, false, false])
    expect(at(detail(), 'frw-preview-text').text()).toBe('log line')
    held.release(apiFake.ok({ ok: true, bulk: bulkOf({ total: 3, processed: 1 }) }, 202))
    await settle(2)
    expect(at(list(), 'frl-progress').text()).toBe('삭제 중 1/3')
    expect(everyDecision().every(isLocked)).toBe(true)
  })

  it('keeps a decided request decided when a read from before the decision answers late', async () => {
    servePreviews()
    const early = deferred<ConversationActivity[]>()
    const late = deferred<ConversationActivity[]>()
    apiFake.on(EVIDENCE_ONE, apiFake.ok({ ok: true, request: evidence(1, { status: 'rejected' }) }))
    const panel = await mountRequests([evidences([evidence(1)])])
    await openList(panel)
    await openDetail('e1')
    expect(everyDecision()).toHaveLength(6)
    panel.once('listActivities', () => early.promise)
    panel.once('listActivities', () => late.promise)
    void panelSession(panel.wrapper).recover({ activities: true })
    await settle()
    await press(at(listRow('e1'), 'frl-reject'))
    expect(everyDecision()).toHaveLength(0)
    early.resolve([evidences([evidence(1)])])
    await settle()
    expect(everyDecision()).toHaveLength(0)
    expect(at(listRow('e1'), 'frl-status').text()).toBe('거절됨')
    late.resolve([evidences([evidence(1, { status: 'expired' })])])
    await settle()
    expect(at(listRow('e1'), 'frl-status').text()).toBe('보관 기간 만료')
  })

  it('drops the question of a window that closes', async () => {
    servePreviews()
    const panel = await mountRequests([evidences(times(2, evidence))])
    await openList(panel)
    await press(at(listRow('e1'), 'frl-accept'))
    await openDetail('e2')
    expect(inPage('fr-question')).toHaveLength(0)
    expect(everyDecision().every((node) => !isLocked(node))).toBe(true)
  })
})

describe('the detail window of a file request', () => {
  it('shows what the request holds and follows its outcome', async () => {
    servePreviews()
    const panel = await mountRequests([evidences([evidence(1), evidence(2)])])
    await openList(panel)
    await openDetail('e1')
    expect(detail().attributes('aria-label')).toBe('shot-1.png · 삭제 대기')
    expect(at(detail(), 'frw-meta').findAll('span').map((node) => node.text())).toEqual(['카드: Login test', '케이스: C-1 · 1회차', '2.0 KB', 'Claude 요청'])
    expect(at(detail(), 'frw-note').text()).toBe('AI 메모: old run')
    await serverHas(panel, evidences([evidence(1, { status: 'skipped', result_code: 'evidence_not_found' }), evidence(2)]))
    expect(detail().attributes('aria-label')).toBe('shot-1.png · 건너뜀')
    expect(at(detail(), 'frw-result').text()).toBe('그 사이에 이미 지워진 파일입니다.')
    expect(inPage('frw-preview').length + inPage('frw-download').length + inPage('frw-foot').length).toBe(0)
  })

  it('drops a preview that comes after another file was opened, and frees the image of the file before', async () => {
    downloadCapture()
    const freed: string[] = []
    URL.revokeObjectURL = (url) => { freed.push(url) }
    const slow = apiFake.hold()
    apiFake.on(UPLOAD_PREVIEW, slow.reply, apiFake.ok({ kind: 'image' }), apiFake.ok({ kind: 'text', content: 'third' }))
    apiFake.on('GET /api/v1/attachment-requests/:id/content', apiFake.ok('png'))
    const panel = await mountRequests([uploads(times(3, upload))])
    await openList(panel)
    await openDetail('u1')
    await openDetail('u2')
    const image = at(detail(), 'frw-preview-image').attributes('src')
    slow.release(apiFake.ok({ kind: 'text', content: 'first' }))
    await settle(2)
    expect(inPage('frw-preview-text')).toHaveLength(0)
    expect(freed).toEqual([])
    await openDetail('u3')
    expect(freed).toEqual([image])
    expect(at(detail(), 'frw-preview-text').text()).toBe('third')
  })

  it('opens an image preview large, and Escape closes only the large view', async () => {
    apiFake.on(EVIDENCE_PREVIEW, apiFake.ok({ kind: 'image', src: 'data:image/png;base64,eA==' }))
    const panel = await mountRequests([evidences([evidence(1)])])
    await openList(panel)
    await openDetail('e1')
    await press(at(detail(), 'preview-image-enlarge'))
    expect(inPage('tl-image-full').map((node) => node.attributes('src'))).toEqual(['data:image/png;base64,eA=='])
    expect(inPage('tl-image-download')[0]!.attributes('download')).toBe('shot-1.png')
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(2)
    expect(inPage('tl-image-viewer')).toHaveLength(0)
    expect(inPage('frw-preview-image')).toHaveLength(1)
  })

  it('closes the large view when the file is gone', async () => {
    apiFake.on(EVIDENCE_PREVIEW, apiFake.ok({ kind: 'image', src: 'data:image/png;base64,eA==' }))
    const panel = await mountRequests([evidences([evidence(1)])])
    await openList(panel)
    await openDetail('e1')
    await press(at(detail(), 'preview-image-enlarge'))
    expect(inPage('tl-image-viewer')).toHaveLength(1)
    await serverHas(panel, evidences([evidence(1, { status: 'deleted' })]))
    expect(inPage('tl-image-viewer')).toHaveLength(0)
  })

  it('reads the preview of an approved upload from the attachment it became, whatever the staged copy answers', async () => {
    const staged = apiFake.hold()
    const approved = (n: number) => upload(n, { status: 'approved', final_doc_id: 'doc-1', final_filename: `file-${n}.md` })
    apiFake.on(UPLOAD_PREVIEW, staged.reply, httpError(410))
    const registered = apiFake.on('GET /api/v1/documents/:id/attachments/:name/read', apiFake.ok({ kind: 'text', content: 'registered' }))
    const panel = await mountRequests([uploads(times(2, upload))])
    await openList(panel)
    await openDetail('u1')
    await serverHas(panel, uploads([approved(1), upload(2)]))
    expect(at(detail(), 'frw-preview-text').text()).toBe('registered')
    staged.release(httpError(410))
    await settle(2)
    expect(at(detail(), 'frw-preview-text').text()).toBe('registered')
    await openDetail('u2')
    expect(inPage('frw-preview-failed')).toHaveLength(1)
    await serverHas(panel, uploads([approved(1), approved(2)]))
    expect(inPage('frw-preview-failed')).toHaveLength(0)
    expect(registered.requests.map((request) => request.path.split('/').at(-2))).toEqual(['file-1.md', 'file-2.md'])
  })

  it('keeps the preview and the chosen way when the chat is read again', async () => {
    const previews = apiFake.on(UPLOAD_PREVIEW, apiFake.ok({ kind: 'text', content: 'hello' }))
    const rows = () => uploads([upload(1, { conflict: sameName() }), upload(2)])
    const panel = await mountRequests([rows()])
    await openList(panel)
    await openDetail('u1')
    await at(detail(), 'frw-overwrite').setValue(true)
    await serverHas(panel, rows())
    expect((at(detail(), 'frw-overwrite').element as HTMLInputElement).checked).toBe(true)
    expect(previews.requests).toHaveLength(1)
  })

  it('overwrites only when it is chosen, and says why a call was refused', async () => {
    servePreviews()
    const panel = await mountRequests([uploads([upload(1, { conflict: sameName() }), upload(2)])])
    apiFake.on(UPLOAD_ONE, conflict(), serverError())
    await openList(panel)
    await press(at(listRow('u1'), 'frl-accept'))
    expect(decisions()).toEqual([])
    await press(at(detail(), 'fr-accept'))
    await at(detail(), 'frw-overwrite').setValue(true)
    await press(at(detail(), 'fr-accept'))
    expect(decisions().map((request) => request.body)).toEqual([
      { decision: 'approve', expected_doc_id: 'doc-1', conflict: 'keep_both' },
      { decision: 'approve', expected_doc_id: 'doc-1', conflict: 'overwrite', expected_existing_sha256: 'c'.repeat(64) },
    ])
    expect(at(detail(), 'frw-error').text()).toBe('서버에서 처리하지 못했습니다. 바뀐 것은 없습니다.')
  })

  it('attaches to a changed target only after the user confirms it', async () => {
    servePreviews()
    const clock = fakeClock()
    const panel = await mountRequests([uploads([upload(1)])])
    const moved = { ok: false, error: { code: 'attachment_target_changed', message: 'moved', details: { current_doc_id: 'doc-2', current_title: 'New card' } } }
    apiFake.on(UPLOAD_ONE, httpError(409, moved), () => {
      store(panel, uploads([upload(1, { status: 'approved' })]))
      return apiFake.ok({ ok: true, request: upload(1, { status: 'approved' }) })
    })
    await press(panel.find('fr-accept'))
    expect(at(detail(), 'fr-question').text()).toContain('카드의 대상 문서가 바뀌었습니다: New card.')
    await clock.advance(400)
    await press(at(detail(), 'fr-question-yes'))
    expect(decisions().map((request) => (request.body as { expected_doc_id: string }).expected_doc_id)).toEqual(['doc-1', 'doc-2'])
    expect(panel.find('tl-file-requests-text').text()).toBe('파일 1건 첨부')
  })

  it('downloads the file under its own name from the title bar, also after the decision', async () => {
    fakeClock()
    servePreviews()
    const { downloads } = downloadCapture()
    apiFake.on('GET /api/v1/evidence-delete-requests/:id/content', apiFake.ok('bytes'))
    const panel = await mountRequests([evidences([evidence(1)])])
    await openList(panel)
    await openDetail('e1')
    expect(detail().find('[data-test="frw-download"]').exists()).toBe(false)
    expect(inPage('frw-download')[0]!.attributes()).toMatchObject({ 'aria-label': 'shot-1.png 다운로드', title: 'shot-1.png 다운로드' })
    await press(inPage('frw-download')[0]!)
    await serverHas(panel, evidences([evidence(1, { status: 'rejected' })]))
    expect(inPage('frw-foot')).toHaveLength(0)
    await press(inPage('frw-download')[0]!)
    expect(downloads.map(({ filename }) => filename)).toEqual(['shot-1.png', 'shot-1.png'])
  })

  it('cannot delete evidence of the report and says what to do', async () => {
    servePreviews()
    apiFake.on(EVIDENCE_ONE, serverError())
    const panel = await mountRequests([evidences([evidence(1, { in_report: true })])])
    await openList(panel)
    await openDetail('e1')
    expect(at(detail(), 'frw-in-report').text()).toContain('「거절」로 닫아 주세요.')
    expect(isLocked(at(detail(), 'fr-accept'))).toBe(true)
    await press(at(detail(), 'fr-reject'))
    expect(at(detail(), 'frw-error').text()).toBe('서버에서 처리하지 못했습니다.')
  })
})
