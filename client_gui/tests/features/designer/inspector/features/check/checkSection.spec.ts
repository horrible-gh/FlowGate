import { describe, expect, it } from 'vitest'
import CheckTab from '@/features/designer/inspector/features/check/CheckTab.vue'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import {
  AC_DOC,
  FLOW,
  NONE_STATE,
  acTarget,
  checkServer,
  finalizeState,
} from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import {
  click,
  el,
  isDisabled,
  mountCheck,
  passReadRetries,
} from '@testkit/seed/features/designer/inspector/features/check/checkScreen'

describe('check section: state shown', () => {
  it('a waiting AC of a Git active Flow shows the check state, Git state, branch, ahead / behind, the Git panel and the open button', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(el(w, 'check-review').attributes('title')).toBe('확인 대기')
    expect(el(w, 'check-git').text()).toBe('반영 방식 선택 대기')
    expect(el(w, 'check-git').attributes('data-tone')).toBe('warning')
    expect(el(w, 'check-git-branch').text()).toBe('브랜치 test2_default_0034')
    expect(w.findAll('[data-test="check-git-note"]').map((note) => note.text())).toEqual(['본 브랜치보다 2커밋 앞서고 0커밋 뒤처져 있습니다'])
    expect(el(w, 'check-open-git').text()).toBe('Git 패널 열기 ↗')
    expect(el(w, 'check-open').attributes('data-icon')).toBe('document')
    expect(el(w, 'check-open').attributes('title')).toBe('열기')
    expect(el(w, 'check-open').text()).toBe('')
    expect(server.documentReads(AC_DOC)).toHaveLength(1)
    expect(server.gitReads(FLOW)).toHaveLength(1)
    expect(server.activityReads()).toHaveLength(1)
    // The section has no final approval of its own (the header has it).
    expect(el(w, 'check-approve').exists()).toBe(false)
  })

  it('the Git panel button asks the Host for the Git tool and the open button opens the AC in its window', async () => {
    closeAllDocumentWindows()
    const opened = windowOpenCapture()
    const server = checkServer()
    const { wrapper: w, intents } = await mountCheck(CheckTab)
    await click(w, 'check-open-git')
    expect(intents).toEqual([{ kind: 'show-tool', tool: 'git' }])
    await click(w, 'check-open')
    expect(opened.calls).toEqual([])
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[AC_DOC, 'view']])
    closeAllDocumentWindows()
    // Looking changes nothing on the server.
    expect(server.approvals()).toHaveLength(0)
  })

  it.each([
    ['none', NONE_STATE, '반영할 Git 작업 없음', [], false],
    ['merged', finalizeState({ status: 'merged', choices: [], merge_commit: 'abcdef0123456789', ahead_count: 0 }), '머지 완료', ['머지 커밋 abcdef0123', '본 브랜치보다 0커밋 앞서고 0커밋 뒤처져 있습니다'], true],
    ['pushed', finalizeState({ status: 'pushed', choices: [], merge_commit: null, ahead_count: null, behind_count: null }), '푸시 완료', [], true],
    ['conflict', finalizeState({ status: 'conflict', choices: [], merge_id: 12 }), '충돌 — 해결이 필요합니다', ['본 브랜치보다 2커밋 앞서고 0커밋 뒤처져 있습니다'], true],
    ['waiting', finalizeState({ status: 'waiting' }), '보류 중', ['본 브랜치보다 2커밋 앞서고 0커밋 뒤처져 있습니다'], true],
    ['unknown', finalizeState({ status: 'reconciling', choices: [] }), 'Git 상태: reconciling', ['본 브랜치보다 2커밋 앞서고 0커밋 뒤처져 있습니다'], true],
  ])('Git state %s shows its wording, notes and branch', async (_label, state, text, notes, branch) => {
    const server = checkServer()
    server.slot = state
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(el(w, 'check-git').text()).toBe(text)
    expect(w.findAll('[data-test="check-git-note"]').map((note) => note.text())).toEqual(notes)
    expect(el(w, 'check-git-branch').exists()).toBe(branch)
  })

  it('an approved AC whose Git finished without its approval shows the retry note', async () => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.status = 'pending_review'
    server.slot = finalizeState({ status: 'merged', choices: [], approval_pending: true, merge_commit: 'abc1234' })
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(w.findAll('[data-test="check-git-note"]')[0].text()).toBe('Git은 끝났고 승인이 남았습니다. 최종 확인을 다시 누르면 승인만 다시 시도합니다.')
  })

  it.each([
    ['approved', '확인됨'],
    ['rejected', '반려됨'],
  ])('AC with review status %s shows its state %s', async (status, text) => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.status = status
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(el(w, 'check-review').attributes('title')).toBe(text)
  })

  it('a draft AC draws no state badge on the line', async () => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.status = 'draft'
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(el(w, 'check-review').exists()).toBe(false)
  })

  it('a final approval job of this AC shows the queued line, and a recovery job says so', async () => {
    const server = checkServer()
    server.slot = finalizeState({ approval_in_flight: true, approval_job: { job_id: 'job_7', status: 'blocked', stage: 'freeze_wait', doc_id: AC_DOC } })
    const { wrapper: w } = await mountCheck(CheckTab)
    expect(el(w, 'check-job').text()).toBe('최종 확인을 처리하는 중입니다(freeze_wait, 작업 job_7).')
    w.unmount()
    server.slot = finalizeState({ approval_job: { job_id: 'job_9', status: 'recovery_required', stage: 'recovery_required', doc_id: AC_DOC } })
    const { wrapper: w2 } = await mountCheck(CheckTab)
    expect(el(w2, 'check-job').text()).toBe('최종 확인 작업 job_9이 복구를 기다립니다. Git 패널에서 확인한 뒤 최종 확인을 다시 누릅니다.')
  })

  it.each([
    ['403', httpError(403, { ok: false, error: { code: 'forbidden', message: 'Forbidden' } }), 'Git 상태를 볼 권한이 없습니다.'],
    ['500', httpError(500, {}), 'Git 상태를 읽지 못했습니다.'],
    ['network', networkError(), 'Git 상태를 읽지 못했습니다.'],
  ])('a failed Git read (%s) shows its reason and keeps the check state and the Git panel', async (_label, refusal, text) => {
    const clock = fakeClock()
    fixedRandom(0)
    const server = checkServer()
    server.failGitRead(refusal, Infinity)
    const { wrapper: w } = await mountCheck(CheckTab)
    await passReadRetries(clock)
    expect(el(w, 'check-git-error').text()).toBe(text)
    expect(el(w, 'check-git').exists()).toBe(false)
    expect(el(w, 'check-review').attributes('title')).toBe('확인 대기')
    expect(isDisabled(w, 'check-open-git')).toBe(false)
  })

  it('read only (revision view, ownership conflict) keeps looking usable', async () => {
    checkServer()
    for (const fields of [{ ownership: 'graph', viewMode: 'revision', readOnly: 'revision' as const }, { ownership: 'conflict', readOnly: 'conflict' as const }]) {
      const { wrapper: w } = await mountCheck(CheckTab, acTarget(fields))
      expect(isDisabled(w, 'check-open-git')).toBe(false)
      expect(isDisabled(w, 'check-open')).toBe(false)
      w.unmount()
    }
  })
})
