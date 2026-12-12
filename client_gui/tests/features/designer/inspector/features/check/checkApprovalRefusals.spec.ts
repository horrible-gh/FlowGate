import { describe, expect, it } from 'vitest'
import CheckAction from '@/features/designer/inspector/features/check/CheckAction.vue'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { AC_DOC, NONE_STATE, OTHER_AC_DOC, acTarget, checkServer, finalizeState } from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import {
  choose,
  el,
  inDialog,
  isDisabled,
  line,
  mountCheck,
  openDialog,
  submit,
} from '@testkit/seed/features/designer/inspector/features/check/checkScreen'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { settle } from '@testkit/time/settle'

const readCounts = (server: ReturnType<typeof checkServer>) =>
  [server.documentReads(), server.gitReads(), server.activityReads()].map((reads) => reads.length)

describe('final approval: refusals are shown and the state is read again', () => {
  it.each([
    ['409 git_busy', httpError(409, { ok: false, error: { code: 'git_busy' } }), '다른 Git 작업이 진행 중이라 거절되었습니다. 잠시 뒤 다시 확인하세요.'],
    [
      '409 merge_target_busy',
      httpError(409, { ok: false, error: { code: 'merge_target_busy', details: {} }, approval: {} }),
      '다른 Git 작업이 진행 중이라 거절되었습니다. 잠시 뒤 다시 확인하세요.',
    ],
    [
      '409 approval_precheck_failed',
      httpError(409, { ok: false, error: { code: 'approval_precheck_failed' } }),
      '지금은 최종 확인할 수 없는 상태라 거절되었습니다. 상태를 다시 읽었습니다.',
    ],
    ['409 state', httpError(409, { detail: 'Invalid review transition' }), '지금 상태에서는 확인할 수 없어 거절되었습니다. 상태를 다시 읽었습니다.'],
    ['403', httpError(403, { ok: false, error: { code: 'approval_precheck_failed' } }), '최종 확인할 권한이 없습니다.'],
    ['404', httpError(404, { detail: 'Document not found' }), '문서를 찾을 수 없습니다.'],
    ['500', httpError(500, {}), '최종 확인을 마치지 못했습니다.'],
    ['network', networkError(), '서버에 연결하지 못했습니다.'],
  ])('%s: the dialog stays open with the reason, the header line too, everything read again', async (_label, refusal, text) => {
    const clock = fakeClock()
    const server = checkServer()
    server.answerNextApproval(refusal)
    const { wrapper: w, intents } = await mountCheck(CheckAction)
    await openDialog(w)
    await submit()
    expect(inDialog('check-dialog')).not.toBeNull()
    expect(inDialog('check-dialog-failure')!.textContent).toBe(text)
    expect(line(w).attributes('data-kind')).toBe('failure')
    expect(line(w).text()).toBe(text)
    if (_label === 'network') {
      await restoreConnection(clock)
      await settle(3)
    }
    expect(readCounts(server)).toEqual([2, 2, 2])
    expect(isDisabled(w, 'check-approve')).toBe(false)
    // A refused call changed nothing: no Canvas read again.
    expect(intents).toEqual([])
    // Opening the dialog again starts clean.
    inDialog('check-dialog-cancel')!.click()
    await settle(3)
    await openDialog(w)
    expect(inDialog('check-dialog-failure')).toBeNull()
  })

  it('422 stale choice: read again — the slot no longer asks, the dialog shows the plain approval', async () => {
    const server = checkServer()
    server.answerNextApproval(httpError(422, { ok: false, error: { code: 'invalid_request' } }))
    server.slot = finalizeState()
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    await choose('merge')
    server.slot = NONE_STATE
    await submit()
    expect(inDialog('check-dialog-failure')!.textContent).toBe('Git 반영 상태가 바뀌어 고른 방식을 쓸 수 없습니다. 상태를 다시 읽었으니 다시 고르세요.')
    expect(inDialog('check-dialog-choices')).toBeNull()
    expect(inDialog('check-dialog-plain')).not.toBeNull()
  })

  it('423 AI running: the reason, the activity read again, the final approval disabled', async () => {
    const server = checkServer()
    server.answerNextApproval(httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED' } }))
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    // A run started meanwhile: the server refuses and the read again knows it.
    server.running = true
    await submit()
    expect(inDialog('check-dialog-failure')!.textContent).toBe('AI 실행 중이라 거절되었습니다. 상태를 다시 읽었습니다.')
    expect(isDisabled(w, 'check-approve')).toBe(true)
  })

  it('409 group_disposed: the reason; the read again knows the group is disposed', async () => {
    const server = checkServer()
    server.answerNextApproval(httpError(409, { detail: `group_disposed: ${AC_DOC}` }))
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    server.acs.get(AC_DOC)!.disposed = true
    await submit()
    expect(line(w).text()).toBe('폐기된 그룹이라 거절되었습니다. 상태를 다시 읽었습니다.')
    inDialog('check-dialog-cancel')!.click()
    await settle(3)
    expect(isDisabled(w, 'check-approve')).toBe(true)
  })

  it('a refusal answered after the Node changed is not shown on the new Node', async () => {
    const server = checkServer()
    const held = apiFake.hold()
    server.answerNextApproval(held.reply)
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    await submit()
    await w.setProps({ target: acTarget({ docId: OTHER_AC_DOC, nodeId: `doc:${OTHER_AC_DOC}`, flowId: 'test2.default.0016' }) })
    held.release(httpError(409, { ok: false, error: { code: 'git_busy' } }))
    await settle(3)
    expect(line(w).exists()).toBe(false)
    expect(inDialog('check-dialog')).toBeNull()
    expect(isDisabled(w, 'check-approve')).toBe(false)
  })
})
