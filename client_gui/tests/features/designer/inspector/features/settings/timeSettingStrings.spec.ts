import { describe, expect, it } from 'vitest'
import ko from '@/app/i18n/ko'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import messages from '@/features/designer/inspector/features/settings/messages'

describe('time setting strings', () => {
  it.each([['ko', ko], ['en', en], ['ja', ja]] as const)('%s has the time setting names and the [number][unit] words', (locale, app) => {
    const run = (app as any).designer.inspector.run_settings
    for (const key of ['time_limit_sec', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs']) expect(run[key], key).toBeTruthy()
    expect(run.time_limit).toBeUndefined(); expect(run.verify_run_minutes).toBeUndefined()
    expect(Object.keys(run.duration).sort()).toEqual(['amount', 'clamped_max', 'clamped_min', 'hour', 'minute', 'part_hour', 'part_minute', 'part_second', 'second', 'unit'])
    const m = messages[locale] as Record<string, any>
    expect(m.ai_judge_mode).toBeUndefined()
    expect(m.test_zone.time_title).toBeTruthy()
    expect(Object.keys(m.test_time).sort()).toEqual(['code_run_hint', 'run_hint'])
    expect(m.test_time.code_run_hint).toContain('{value}')
    expect(m.test_time.run_hint).toContain('{value}')
  })
})
