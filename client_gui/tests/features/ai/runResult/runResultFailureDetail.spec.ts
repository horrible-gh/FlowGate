import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { eventLine, failureDetail, failureLine, type HasKey, type Translate } from '@/features/ai/runResult/runResultView'
import { installRunResultMessages } from '@/features/ai/runResult/messages'
import { toFlowCommandResult } from '@/features/project/commandResultApi'

// The failure reason of a run result ends with the server's code in brackets, so it is worded here: a review that
// ended without passing has a sentence in ko / en / ja, and a detail this screen does not know stays as it was sent.
registerAppMessages(i18n)
installRunResultMessages(i18n.global)
const t: Translate = (key, values) => i18n.global.t(key, values ?? {})
const te: HasKey = key => i18n.global.te(key)
const STOPS = ['review_count_exhausted', 'retry_exhausted', 'total_timeout', 'review_verdict_hold', 'review_stalled', 'restart_orphaned']

function failed(detail: string | null, code = 'auto_approval_failed') {
  return toFlowCommandResult({
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', ended: true, state: 'failed',
    idle_reason: 'needs_intervention', next_state: 'needs_intervention', counts: { done: 0, failed: 1, waiting: 0 },
    nodes: [], failure: { node_key: 'gn_1', title: 'Card A', code, detail }, failures: [], roles: {}, message_count: 0, messages: [],
  })
}

describe('the failure reason of a run result is worded, not a code', () => {
  it.each(['ko', 'en', 'ja'] as const)('every review stop has its sentence (%s)', locale => {
    i18n.global.locale.value = locale
    for (const stop of STOPS) {
      const line = failureLine(t, te, failed(`review_not_passed:${stop}`))
      expect(line).not.toContain('review_not_passed')
      expect(line).not.toContain(stop)
      expect(line).toContain(`(${t(`gui.runResult.failure_detail.${stop}`)})`)
      expect(failureDetail(t, te, stop)).toBe(t(`gui.runResult.failure_detail.${stop}`))
    }
  })

  it('reads as the sentence the user saw, without the code', () => {
    i18n.global.locale.value = 'ko'
    expect(failureLine(t, te, failed('review_not_passed:review_count_exhausted')))
      .toBe('Card A: 자동 승인이 되지 않았습니다 (검수 횟수를 모두 사용했습니다)')
  })

  it('keeps a detail it does not know as sent, and none as none', () => {
    i18n.global.locale.value = 'ko'
    expect(failureLine(t, te, failed('inactive', 'other'))).toContain('(inactive)')
    expect(failureLine(t, te, failed('review_not_passed:something_new'))).toContain('(review_not_passed:something_new)')
    expect(failureLine(t, te, failed('exit code 1: boom'))).toContain('(exit code 1: boom)')
    expect(failureLine(t, te, failed(null))).toBe('Card A: 자동 승인이 되지 않았습니다')
    expect(failureDetail(t, te, '  ')).toBe('')
  })

  it('omits a card AI refusal cause from the summary while retaining it in the event detail', () => {
    i18n.global.locale.value = 'ko'
    expect(failureLine(t, te, failed('inactive', 'ai_unavailable'))).toBe('Card A: AI를 사용할 수 없습니다')
    const message = { kind: 'event', error: true, code: 'ai_unavailable', detail: 'inactive' }
    expect(eventLine(t, te, message as never)).toContain('(inactive)')
  })

  it('words the same detail in the details window event line', () => {
    i18n.global.locale.value = 'ko'
    const message = { kind: 'event', error: true, code: 'auto_approval_failed', detail: 'review_not_passed:retry_exhausted' }
    expect(eventLine(t, te, message as never)).toBe('자동 승인이 되지 않았습니다 (검수가 통과하지 못한 채 끝났습니다)')
  })
})
