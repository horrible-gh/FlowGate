import { beforeEach, describe, expect, it } from 'vitest'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { forbidden, networkError, serverError } from '@testkit/network/httpErrors'
import { qnaMountTab, qnaItemEl, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaDoc, qnaPassReadRetries, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaIsDisabled, qnaSend, qnaSubmitOf, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('a failed read of the questions', () => {
  it('shows the error with a retry, and the retry reads again', async () => {
    server.refuseNext('read', forbidden('Insufficient permissions'))
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(wrapper.find('[data-test="inspector-pane-state"]').attributes('data-state')).toBe('error')
    expect(wrapper.text()).toContain('이 문서의 질문을 볼 권한이 없습니다.')
    await wrapper.find('[data-test="inspector-pane-retry"]').trigger('click')
    await settle(3)
    expect(server.reads()).toHaveLength(2)
    expect(qnaOrder(wrapper)).toHaveLength(4)
  })

  // Only a dropped connection waits: the shared API sends the read again after growing waits before it gives up.
  it('words a network failure of the read as such', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    server.failReads('read', networkError())
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaPassReadRetries(clock)
    await settle(3)
    expect(wrapper.find('[data-test="inspector-pane-state"]').attributes('data-state')).toBe('error')
    expect(wrapper.text()).toContain('서버에 연결하지 못했습니다.')
    server.failReads('read', null)
    await restoreConnection(clock)
  })

  it('does not send a saved answer again from the old form when the read after it fails, and leaves the other questions open', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 13)
    await qnaWrite(13, '완료 기준')
    server.refuseNext('read', serverError())
    await qnaSend(13)
    expect(server.answers()).toHaveLength(1)
    expect(qnaItemEl(wrapper, 13).attributes('data-state')).toBe('waiting')
    await qnaWrite(13, '완료 기준 다시')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    await qnaSubmitOf(13).trigger('click')
    await settle(3)
    expect(server.answers()).toHaveLength(1)
    await qnaOpenWindow(wrapper, 12)
    await qnaWrite(12, '필요합니다')
    expect(qnaIsDisabled(qnaSubmitOf(12))).toBe(false)
    // The read again (here the retry) shows the answer.
    await wrapper.find('[data-test="inspector-pane-retry"]').trigger('click')
    await settle(3)
    expect(qnaItemEl(wrapper, 13).attributes('data-state')).toBe('answered')
    expect(server.item(qnaDoc, 13).answers).toHaveLength(1)
  })
})
