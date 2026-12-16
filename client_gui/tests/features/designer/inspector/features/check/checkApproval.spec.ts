import { describe, expect, it } from 'vitest'
import CheckAction from '@/features/designer/inspector/features/check/CheckAction.vue'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import {
  AC_DOC,
  FLOW,
  NONE_STATE,
  checkServer,
  docRow,
  finalizeState,
  handedOffBody,
  queuedBody,
} from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import {
  choiceLabels,
  choose,
  click,
  el,
  inDialog,
  isDisabled,
  line,
  mountCheck,
  mountProbe,
  openDialog,
  selectedChoice,
  settleRefresh,
  submit,
} from '@testkit/seed/features/designer/inspector/features/check/checkScreen'

const readCounts = (server: ReturnType<typeof checkServer>) =>
  [server.documentReads(), server.gitReads(), server.activityReads()].map((reads) => reads.length)

describe('final approval: dialog and calls', () => {
  it('a waiting AC shows the final approval button; the dialog offers the server choices, starts on the default without push, names the target', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckAction)
    expect(el(w, 'check-approve').text()).toBe('최종 확인')
    expect(isDisabled(w, 'check-approve')).toBe(false)
    expect(line(w).exists()).toBe(false)
    await openDialog(w)
    expect(choiceLabels()).toEqual(['머지 + 푸시', '머지만 — 푸시는 나중에', '대기 — 반영은 나중에'])
    expect(selectedChoice()).toBe('merge_only')
    expect(inDialog('check-dialog-target')!.textContent).toBe('병합 대상: main')
    expect(server.approvals()).toHaveLength(0)
  })

  it('merge with push sends one call with the choice, reads everything again, closes the dialog and shows the result line', async () => {
    const server = checkServer()
    const { wrapper: w, intents } = await mountCheck(CheckAction)
    await openDialog(w)
    await choose('merge')
    await submit()
    expect(server.approvals()).toHaveLength(1)
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null, git_action: 'merge' })
    expect(readCounts(server)).toEqual([2, 2, 2])
    expect(inDialog('check-dialog')).toBeNull()
    expect(el(w, 'check-approve').exists()).toBe(false)
    expect(line(w).attributes('data-kind')).toBe('outcome')
    expect(line(w).text()).toBe('최종 확인했습니다 — 머지·푸시 완료 abcdef0123')
    // The Canvas card and the header are read again quietly (no review event on the Git path).
    expect(intents).toEqual([{ kind: 'refresh-flow', flowId: FLOW }])
  })

  it('merge only: merged locally, not pushed', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    await submit()
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null, git_action: 'merge_only' })
    expect(line(w).text()).toBe('최종 확인했습니다 — 머지 완료(푸시 전) abcdef0123')
  })

  it('wait: approved, the Git slot keeps waiting for the Git panel', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    await choose('wait')
    await submit()
    // The wait choice rides on no Git action: the request is a plain approval.
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null })
    expect(line(w).text()).toBe('최종 확인했습니다.')
  })

  it('nothing to reflect (none): a plain final approval, no choice asked', async () => {
    const server = checkServer()
    server.slot = NONE_STATE
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    expect(inDialog('check-dialog-choices')).toBeNull()
    expect(inDialog('check-dialog-plain')!.textContent).toBe('Git 반영 방식은 묻지 않습니다. 반영할 것이 생기면 Git 패널에서 합니다.')
    await submit()
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null })
    expect(line(w).text()).toBe('최종 확인했습니다.')
  })

  it('the Git state cannot be read (403): still a plain final approval (the v0.1 dialog does the same)', async () => {
    const server = checkServer()
    server.failGitRead(httpError(403, { ok: false, error: { code: 'forbidden' } }))
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    expect(inDialog('check-dialog-plain')).not.toBeNull()
    await submit()
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null })
  })

  it('cancel closes the dialog without a call', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    inDialog('check-dialog-cancel')!.click()
    await settle(3)
    expect(inDialog('check-dialog')).toBeNull()
    expect(server.approvals()).toHaveLength(0)
  })

  it('handed to a conflict review: the line says so and the Git panel opens; the AC still waits', async () => {
    const server = checkServer()
    server.answerNextApproval(() => {
      server.slot = finalizeState({ status: 'conflict', choices: [], merge_id: 12 })
      return apiFake.ok(handedOffBody(['a.py', 'b.py']))
    })
    const { wrapper: w, intents } = await mountCheck(CheckAction)
    await openDialog(w)
    await choose('merge')
    await submit()
    expect(line(w).text()).toBe('충돌 2건이 있어 확인이 보류되었습니다. Git 패널에서 해결하세요.')
    expect(intents).toEqual([{ kind: 'show-tool', tool: 'git' }, { kind: 'refresh-flow', flowId: FLOW }])
    expect(el(w, 'check-approve').exists()).toBe(true)
  })

  it('a failed Git step beside a standing approval: warning line and the Git panel opens', async () => {
    const server = checkServer()
    server.answerNextApproval((docId) => {
      server.acs.get(docId)!.status = 'approved'
      return apiFake.ok({ ok: true, git: { ok: false, error: { code: 'base_dirty' } }, approval: { approved: true }, document: docRow(docId, 'approved') })
    })
    const { wrapper: w, intents } = await mountCheck(CheckAction)
    await openDialog(w)
    await submit()
    expect(line(w).text()).toBe('최종 확인했지만 Git 반영이 실패했습니다. Git 패널에서 확인하세요.')
    expect(line(w).find('[data-tone="warning"]').exists()).toBe(true)
    expect(intents).toEqual([{ kind: 'show-tool', tool: 'git' }, { kind: 'refresh-flow', flowId: FLOW }])
  })

  it('queued: the job holds the group (approval running reason); its event approves later and the line goes', async () => {
    const clock = fakeClock()
    const server = checkServer()
    server.answerNextApproval(() => {
      server.slot = finalizeState({ approval_in_flight: true, approval_job: { job_id: 'job_2', status: 'blocked', stage: 'freeze_wait', doc_id: AC_DOC } })
      return apiFake.ok(queuedBody('job_2'))
    })
    const { wrapper: w, frames } = await mountCheck(CheckAction)
    frames.open()
    await openDialog(w)
    await choose('merge')
    await submit()
    expect(isDisabled(w, 'check-approve')).toBe(true)
    expect(line(w).text()).toBe('이 흐름의 최종 확인을 서버가 처리하는 중입니다.')
    // The job finishes: the server approves and tells.
    server.acs.get(AC_DOC)!.status = 'approved'
    server.slot = finalizeState({ status: 'merged', choices: [], merge_commit: 'abcdef0123456789' })
    frames.emit('git_approval_job_changed', { groupId: FLOW, payload: { status: 'succeeded' } })
    frames.emit('doc_review_status_changed', { docId: AC_DOC, groupId: FLOW })
    await settleRefresh(clock)
    expect(el(w, 'check-approve').exists()).toBe(false)
    expect(line(w).exists()).toBe(false)
    expect(w.find('[data-test="inspector-check-action"]').exists()).toBe(false)
  })

  it('while the call waits the button is busy and a second click sends nothing', async () => {
    const server = checkServer()
    const held = apiFake.hold()
    server.answerNextApproval(held.reply)
    const { wrapper: w } = await mountCheck(CheckAction)
    await openDialog(w)
    await submit()
    expect(w.get('[data-test="inspector-check-action"]').attributes('data-busy')).toBe('approve')
    expect(isDisabled(w, 'check-approve')).toBe(true)
    inDialog('check-dialog-submit')!.click()
    await click(w, 'check-approve')
    // The dialog cannot be closed while waiting.
    inDialog('check-dialog-cancel')!.click()
    await settle(3)
    expect(inDialog('check-dialog')).not.toBeNull()
    server.acs.get(AC_DOC)!.status = 'approved'
    held.release(apiFake.ok({ document: docRow(AC_DOC, 'approved') }))
    await settle(3)
    expect(server.approvals()).toHaveLength(1)
    expect(el(w, 'check-approve').exists()).toBe(false)
  })
})

describe('final approval: the composable guards', () => {
  it('a choice the server does not offer now is not sent: a plain final approval', async () => {
    const server = checkServer()
    server.slot = NONE_STATE
    const state = await mountProbe()
    expect(state.offer.value.choices).toEqual([])
    expect(await state.approve('merge')).toBe(true)
    await settle(3)
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null })
  })

  it('an offered choice is sent as chosen', async () => {
    const server = checkServer()
    const state = await mountProbe()
    await state.approve('merge')
    await settle(3)
    expect(server.approvals()[0].body).toEqual({ doc_id: AC_DOC, comment: null, git_action: 'merge' })
  })

  it('busy lasts until the state is read again, so the old "under review" never offers the approval twice', async () => {
    const server = checkServer()
    const { wrapper: w } = await mountCheck(CheckAction)
    // The next document read is the one that follows the answer.
    const release = server.holdNextDocumentRead()
    await openDialog(w)
    await choose('merge')
    await submit()
    // Answered (approved), but the AC is not read again yet.
    expect(server.approvals()).toHaveLength(1)
    expect(w.get('[data-test="inspector-check-action"]').attributes('data-busy')).toBe('approve')
    expect(isDisabled(w, 'check-approve')).toBe(true)
    await click(w, 'check-approve')
    inDialog('check-dialog-submit')?.click()
    await settle(3)
    expect(server.approvals()).toHaveLength(1)
    release()
    await settle(3)
    expect(el(w, 'check-approve').exists()).toBe(false)
  })
})
