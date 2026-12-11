import { describe, expect, it } from 'vitest'
import CheckTab from '@/features/designer/inspector/features/check/CheckTab.vue'
import { CHECK_ACTIVITY_EVENTS, CHECK_DOCUMENT_EVENTS, CHECK_GIT_EVENTS } from '@/features/designer/inspector/features/check/useCheck'
import { fakeClock } from '@testkit/time/fakeClock'
import {
  AC_DOC,
  FLOW,
  OTHER_AC_DOC,
  OTHER_FLOW,
  checkServer,
  finalizeState,
} from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import { el, mountCheck, settleRefresh } from '@testkit/seed/features/designer/inspector/features/check/checkScreen'

describe('check section: server events read again', () => {
  it('listens to the document, Git and AI activity events only', async () => {
    checkServer()
    const { frames } = await mountCheck(CheckTab)
    const [connection] = frames.connections()
    for (const event of [...CHECK_DOCUMENT_EVENTS, ...CHECK_GIT_EVENTS, ...CHECK_ACTIVITY_EVENTS]) {
      expect(frames.listened(connection, event), event).toBeGreaterThan(0)
    }
    expect(frames.listened(connection, 'qna_q_registered')).toBe(0)
    expect(frames.listened(connection, 'test_run_started')).toBe(0)
  })

  it('a Git frame of the Flow reads the Git state again; another Flow does not', async () => {
    const clock = fakeClock()
    const server = checkServer()
    const { wrapper: w, frames } = await mountCheck(CheckTab)
    frames.open()
    server.slot = finalizeState({ status: 'merged', choices: [], merge_commit: 'fedcba9876543210' })
    frames.emit('git_pending_changed', { groupId: OTHER_FLOW, payload: { status: 'merged' } })
    await settleRefresh(clock)
    expect(server.gitReads(FLOW)).toHaveLength(1)
    for (const event of ['git_pending_changed', 'git_finalize_done', 'git_approval_job_changed', 'git_merge_conflict']) {
      const before = server.gitReads(FLOW).length
      frames.emit(event, { groupId: FLOW, payload: { group_id: FLOW } })
      await settleRefresh(clock)
      expect(server.gitReads(FLOW).length, event).toBe(before + 1)
    }
    expect(el(w, 'check-git').text()).toBe('머지 완료')
  })

  it('the Git frames that end a final approval (git_finalize_done, git_approval_job_changed) read the AC again too', async () => {
    const clock = fakeClock()
    const server = checkServer()
    const { wrapper: w, frames } = await mountCheck(CheckTab)
    frames.open()
    server.acs.get(AC_DOC)!.status = 'approved'
    frames.emit('git_finalize_done', { groupId: FLOW, payload: { group_id: FLOW, status: 'merged' } })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(2)
    expect(el(w, 'check-review').attributes('title')).toBe('확인됨')
    frames.emit('git_approval_job_changed', { groupId: FLOW, payload: { status: 'succeeded' } })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(3)
    // git_pending_changed is a Git slot signal only: the AC is not read for it.
    frames.emit('git_pending_changed', { groupId: FLOW })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(3)
    // Another Flow's frames read nothing.
    frames.emit('git_finalize_done', { groupId: OTHER_FLOW })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(3)
  })

  it('doc_review_status_changed of the AC reads the AC and its Git state again', async () => {
    const clock = fakeClock()
    const server = checkServer()
    const { wrapper: w, frames } = await mountCheck(CheckTab)
    frames.open()
    server.acs.get(AC_DOC)!.status = 'approved'
    frames.emit('doc_review_status_changed', { docId: AC_DOC, groupId: FLOW, payload: { prev_status: 'pending_review', next_status: 'approved' } })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(2)
    expect(el(w, 'check-review').attributes('title')).toBe('확인됨')
    // Another document's change reads nothing.
    frames.emit('doc_review_status_changed', { docId: OTHER_AC_DOC, groupId: 'test2.default.0016' })
    await settleRefresh(clock)
    expect(server.documentReads()).toHaveLength(2)
  })

  it('a reconnect reads every resource again', async () => {
    const clock = fakeClock()
    const server = checkServer()
    const { frames } = await mountCheck(CheckTab)
    frames.open()
    frames.reconnect()
    await settleRefresh(clock)
    expect([server.documentReads(), server.gitReads(), server.activityReads()].map((reads) => reads.length)).toEqual([2, 2, 2])
  })
})
