import { describe, expect, it } from 'vitest'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import { eventLine, failureDetail, failureLine, type HasKey, type Translate } from '@/features/ai/runResult/runResultView'
import { installRunResultMessages } from '@/features/ai/runResult/messages'
import { prepareInspectorI18n } from '../designer/inspector/support/inspectorSupport'

// F134 (B): the run result window's 「실패 사유」 ended with the server's code in brackets
// (`자동 승인이 되지 않았습니다 (review_not_passed:review_count_exhausted)`). A review that ended without passing is
// worded in ko / en / ja; a detail this screen does not know stays as sent.
const i18n = prepareInspectorI18n()
installRunResultMessages(i18n.global)                                   // the windows merge their own words (gui.runResult)
const t: Translate = (key, values) => i18n.global.t(key, values ?? {})
const te: HasKey = key => i18n.global.te(key)
const STOPS = ['review_count_exhausted', 'retry_exhausted', 'total_timeout', 'review_verdict_hold', 'review_stalled', 'restart_orphaned']

function failed(detail: string | null, code = 'auto_approval_failed') {
  return toFlowCommandResult({
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', ended: true, state: 'failed',
    idle_reason: 'needs_intervention', next_state: 'needs_intervention', counts: { done: 0, failed: 1, waiting: 0 },
    nodes: [], failure: { node_key: 'gn_1', title: 'F3-2', code, detail }, failures: [], roles: {}, message_count: 0, messages: [],
  })
}

describe('F134: the failure reason of a run result is worded, not a code', () => {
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
      .toBe('F3-2: 자동 승인이 되지 않았습니다 (검수 횟수를 모두 사용했습니다)')
  })

  it('keeps a detail it does not know as sent, and none as none', () => {
    i18n.global.locale.value = 'ko'
    expect(failureLine(t, te, failed('inactive', 'ai_unavailable'))).toBe('F3-2: AI를 사용할 수 없습니다 (inactive)')
    expect(failureLine(t, te, failed('review_not_passed:something_new'))).toContain('(review_not_passed:something_new)')
    expect(failureLine(t, te, failed('exit code 1: boom'))).toContain('(exit code 1: boom)')
    expect(failureLine(t, te, failed(null))).toBe('F3-2: 자동 승인이 되지 않았습니다')
    expect(failureDetail(t, te, '  ')).toBe('')
  })

  it('words the same detail in the details window event line', () => {
    i18n.global.locale.value = 'ko'
    const message = { kind: 'event', error: true, code: 'auto_approval_failed', detail: 'review_not_passed:retry_exhausted' }
    expect(eventLine(t, te, message as never)).toBe('자동 승인이 되지 않았습니다 (검수가 통과하지 못한 채 끝났습니다)')
  })
})
