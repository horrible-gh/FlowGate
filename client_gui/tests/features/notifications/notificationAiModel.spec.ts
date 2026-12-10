import { describe, expect, it } from 'vitest'
import { aiNotificationState, aiNotificationTitle, relativeNotificationTime } from '@/features/notifications/notificationAiModel'
import { finishedAiRun } from '@testkit/seed/features/notifications/notificationReplies'

describe('AI notification model', () => {
  it('keeps success, failure, confirmed cancellation and unknown distinct', () => {
    expect(aiNotificationState(finishedAiRun)).toBe('success')
    expect(aiNotificationState({ run_id: 'r', succeeded: false })).toBe('failure')
    expect(aiNotificationState({ run_id: 'r', succeeded: false, stop_code: 'cancelled' })).toBe('stopped')
    expect(aiNotificationState({ run_id: 'r', stop_code: 'future_code' })).toBe('unknown')
    expect(aiNotificationTitle({ run_id: 'r', doc_ref: 'p.m.1.0002-TR' })).toBe('1.0002-TR')
    expect(relativeNotificationTime('invalid', 'ko')).toBeNull()
  })
})
