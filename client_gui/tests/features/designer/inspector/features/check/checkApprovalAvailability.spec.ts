import { describe, expect, it } from 'vitest'
import CheckAction from '@/features/designer/inspector/features/check/CheckAction.vue'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  AC_DOC,
  FLOW,
  acTarget,
  checkServer,
  finalizeState,
} from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import {
  click,
  el,
  inDialog,
  isDisabled,
  line,
  mountCheck,
  settleRefresh,
} from '@testkit/seed/features/designer/inspector/features/check/checkScreen'

describe('final approval: availability inputs', () => {
  it('an AI run of the group disables it with its reason; a click sends nothing', async () => {
    const server = checkServer()
    server.running = true
    const { wrapper: w } = await mountCheck(CheckAction)
    expect(isDisabled(w, 'check-approve')).toBe(true)
    expect(line(w).attributes('data-kind')).toBe('reason')
    expect(line(w).text()).toBe('AI 실행 중이라 확인할 수 없습니다.')
    await click(w, 'check-approve')
    expect(inDialog('check-dialog')).toBeNull()
  })

  it('a disposed group disables it', async () => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.disposed = true
    const { wrapper: w } = await mountCheck(CheckAction)
    expect(line(w).text()).toBe('폐기된 그룹이라 확인할 수 없습니다.')
  })

  it("the server still runs this flow's final approval: disabled until its event says it is free", async () => {
    const clock = fakeClock()
    const server = checkServer()
    server.slot = finalizeState({ approval_in_flight: true, approval_job: null })
    const { wrapper: w, frames } = await mountCheck(CheckAction)
    frames.open()
    expect(isDisabled(w, 'check-approve')).toBe(true)
    expect(line(w).text()).toBe('이 흐름의 최종 확인을 서버가 처리하는 중입니다.')
    server.slot = finalizeState()
    frames.emit('git_finalize_done', { groupId: FLOW })
    await settleRefresh(clock)
    expect(isDisabled(w, 'check-approve')).toBe(false)
    expect(line(w).exists()).toBe(false)
  })

  it('a recovery job leaves the retry to the person: usable', async () => {
    const server = checkServer()
    server.slot = finalizeState({ approval_in_flight: true, approval_job: { job_id: 'job_9', status: 'recovery_required', stage: 'recovery_required', doc_id: AC_DOC } })
    const { wrapper: w } = await mountCheck(CheckAction)
    expect(isDisabled(w, 'check-approve')).toBe(false)
  })

  it('a Graph revision view: shown disabled with the read-only reason; the draft view: usable', async () => {
    checkServer()
    const { wrapper: w } = await mountCheck(CheckAction, acTarget({ ownership: 'graph', viewMode: 'revision', readOnly: 'revision' }))
    expect(isDisabled(w, 'check-approve')).toBe(true)
    expect(line(w).text()).toBe('Graph revision 보기에서는 확인할 수 없습니다. draft 보기로 옮기세요.')
    await w.setProps({ target: acTarget({ ownership: 'graph', viewMode: 'draft', readOnly: null }) })
    await settle(3)
    expect(isDisabled(w, 'check-approve')).toBe(false)
  })

  it('an ownership conflict: disabled with the conflict reason', async () => {
    checkServer()
    const { wrapper: w } = await mountCheck(CheckAction, acTarget({ ownership: 'conflict', viewMode: 'revision', readOnly: 'conflict' }))
    expect(line(w).text()).toBe('소유 충돌 플로우라 확인할 수 없습니다.')
  })

  it('the read status wins over the Canvas one; an approved AC shows nothing (no empty place)', async () => {
    const server = checkServer()
    server.acs.get(AC_DOC)!.status = 'approved'
    const { wrapper: w } = await mountCheck(CheckAction)
    expect(el(w, 'inspector-check-action').exists()).toBe(false)
  })
})
