import { describe, expect, it } from 'vitest'
import ko from '@/app/i18n/ko'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import messages from '@/features/designer/inspector/features/settings/messages'

describe('time setting strings', () => {
  it.each([['ko', ko], ['en', en], ['ja', ja]] as const)('%s has the time setting names and the [number][unit] words', (locale, app) => {
    const run = (app as any).designer.inspector.run_settings
    for (const key of ['time_limit_sec', 'verify_run_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs']) expect(run[key], key).toBeTruthy()
    expect(run.time_limit).toBeUndefined(); expect(run.verify_run_minutes).toBeUndefined(); expect(run.auto_case_timeout_sec).toBeUndefined()
    expect(Object.keys(run.duration).sort()).toEqual(['amount', 'clamped_max', 'clamped_min', 'hour', 'minute', 'part_hour', 'part_minute', 'part_second', 'second', 'unit'])
    const m = messages[locale] as Record<string, any>
    expect(Object.keys(m.ai_judge_mode)).toEqual(['case_count', 'fixed'])
    expect(m.test_zone.time_title).toBeTruthy()
    expect(Object.keys(m.test_time).sort()).toEqual(['mode_case_count_hint', 'mode_fixed_hint', 'run_hint', 'runs_hint'])
  })
})
