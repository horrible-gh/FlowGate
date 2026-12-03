/**
 * flowgate.v02test.0053 0003-T (1-A) — the two 검증 options of a work card (실행 AI's advanced ⚙): their place, the value a
 * combo entry stands for (a preset, a custom whole number inside the range; managed per card only, default 10 runs / 5 minutes —
 * 0002-CH turn 68), the combo's options and the strings of the three locales.
 * flowgate.v02test.0081 (0029-T): 검증 1회 시간 is seconds now (`verify_run_sec`, 60..1800, a [number][unit] box — see
 * durationModel.0081.spec); the custom-entry combo is the verification count's and the test card's fixed AI judgement count's.
 */
import { describe, expect, it } from 'vitest'
import { computed } from 'vue'
import {
  CARD_SETTINGS_FIELDS,
  CARD_SETTINGS_INVALID_REASONS,
  DURATION_DEFAULT,
  DURATION_FIELDS,
  VERIFY_CUSTOM,
  VERIFY_FIELDS,
  VERIFY_RANGE,
  cardSettingsChoiceOptions,
  cardSettingsDurationDefault,
  cardSettingsFailureKey,
  cardSettingsIsVerifyField,
  cardSettingsValueOf,
  cardSettingsVerifyCustomValue,
  cardSettingsVerifyOptions,
  type CardSettingsDurationField,
  type CardSettingsFacts,
  type CardSettingsField,
} from '@/features/designer/inspector/features/settings/cardSettingsModel'
import { AI_ADVANCED_FIELDS, AI_FIELDS, AI_GEAR_FIELDS } from '@/features/designer/inspector/features/settings/cardRolesModel'
import messages from '@/features/designer/inspector/features/settings/messages'
import { useSettingsFieldText, type FieldView } from '@/features/designer/inspector/features/settings/useSettingsFieldText'
import { prepareInspectorI18n } from '../support/inspectorSupport'

const RUNS_PRESETS = [1, 2, 3, 5, 10]

describe('검증 options — where they live', () => {
  it('a work card has both, under the 실행 AI ⚙ after the time limit; a test and a plan card have neither', () => {
    expect(VERIFY_FIELDS).toEqual(['verify_max_runs', 'ai_judge_runs'])
    expect(CARD_SETTINGS_FIELDS.run).toEqual(expect.arrayContaining(['verify_max_runs', 'verify_run_sec']))
    expect(CARD_SETTINGS_FIELDS.test).not.toEqual(expect.arrayContaining(['verify_max_runs']))
    expect(CARD_SETTINGS_FIELDS.plan).not.toEqual(expect.arrayContaining(['verify_max_runs']))
    expect(AI_GEAR_FIELDS.execution).toEqual(['restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec'])
    expect(AI_ADVANCED_FIELDS.run).toEqual(expect.arrayContaining(['verify_max_runs', 'verify_run_sec']))
    expect(AI_FIELDS.run).toEqual(expect.arrayContaining(['verify_max_runs', 'verify_run_sec']))
    expect(AI_FIELDS.test as readonly string[]).not.toContain('verify_max_runs')
    expect(AI_FIELDS.plan as readonly string[]).not.toContain('verify_run_sec')
    expect(cardSettingsIsVerifyField('verify_max_runs')).toBe(true)
    expect(cardSettingsIsVerifyField('ai_judge_runs')).toBe(true)
    expect(cardSettingsIsVerifyField('time_limit_sec')).toBe(false)
    expect(cardSettingsIsVerifyField('verify_run_sec')).toBe(false)
  })
})

describe('검증 options — the value a combo entry stands for', () => {
  it.each([
    ['verify_max_runs', '', undefined],          // no blank entry any more: nothing is sent
    ['ai_judge_runs', '', undefined],
    ['ai_judge_runs', '7', 7],
    ['verify_max_runs', '5', 5],
    ['verify_max_runs', '7', 7],
    ['verify_max_runs', '999', 999],
    ['verify_max_runs', '1000', 1000],
    ['verify_max_runs', '100000', 100000],
    ['ai_judge_runs', '1', 1],
    ['verify_max_runs', '0', undefined],
    ['ai_judge_runs', '0', undefined],
    ['ai_judge_runs', '2.5', undefined],
    ['ai_judge_runs', '-3', undefined],
    ['verify_max_runs', 'abc', undefined],
    ['verify_max_runs', VERIFY_CUSTOM, undefined],
  ] as const)('%s “%s” is sent as %s', (field, text, expected) => {
    expect(cardSettingsValueOf(field, text)).toBe(expected)
  })

  it('a custom entry is a whole number inside the range, spaces around it allowed', () => {
    expect(cardSettingsVerifyCustomValue('ai_judge_runs', ' 12 ')).toBe(12)
    expect(cardSettingsVerifyCustomValue('ai_judge_runs', '0')).toBeUndefined()
    expect(cardSettingsVerifyCustomValue('verify_max_runs', '1e2')).toBeUndefined()
    expect(cardSettingsVerifyCustomValue('verify_max_runs', '')).toBeUndefined()
    expect(cardSettingsVerifyCustomValue('verify_max_runs', '1000')).toBe(1000)   // 0003-T: 'a whole number of 1 or more' — no upper bound
    expect(cardSettingsVerifyCustomValue('verify_max_runs', '0')).toBeUndefined()
    expect(cardSettingsVerifyCustomValue('verify_max_runs', '99999999999999999999')).toBeUndefined()   // beyond a safe integer
    expect(VERIFY_RANGE).toEqual({ verify_max_runs: [1, null], ai_judge_runs: [1, null] })
  })
})

describe('검증 options — the combo', () => {
  it('the server presets (no system default entry), then 사용자 정의', () => {
    expect(cardSettingsVerifyOptions('verify_max_runs', RUNS_PRESETS, 3).map((o) => [o.value, o.key, o.params])).toEqual([
      ['1', 'count.times', { n: 1 }],
      ['2', 'count.times', { n: 2 }],
      ['3', 'count.times', { n: 3 }],
      ['5', 'count.times', { n: 5 }],
      ['10', 'count.times', { n: 10 }],
      [VERIFY_CUSTOM, 'option.custom', {}],
    ])
    expect(cardSettingsVerifyOptions('ai_judge_runs', RUNS_PRESETS, 5).map((o) => o.value)).toEqual(['1', '2', '3', '5', '10', VERIFY_CUSTOM])
    expect(cardSettingsVerifyOptions('ai_judge_runs', RUNS_PRESETS, 10).every((o) => o.key !== null)).toBe(true)
  })

  it('a stored custom value stays shown, in order, so opening a card changes nothing', () => {
    expect(cardSettingsVerifyOptions('verify_max_runs', RUNS_PRESETS, 7).map((o) => o.value)).toEqual(['1', '2', '3', '5', '7', '10', VERIFY_CUSTOM])
    expect(cardSettingsVerifyOptions('ai_judge_runs', RUNS_PRESETS, 17).map((o) => o.value)).toEqual(['1', '2', '3', '5', '10', '17', VERIFY_CUSTOM])
    expect(cardSettingsVerifyOptions('verify_max_runs', RUNS_PRESETS, 5).map((o) => o.value)).toEqual(['1', '2', '3', '5', '10', VERIFY_CUSTOM])
    expect(cardSettingsChoiceOptions('ai_judge_runs', RUNS_PRESETS, 17).map((o) => o.value)).toContain('17')
  })

  it('a server that has no presets yet still offers 사용자 정의', () => {
    expect(cardSettingsVerifyOptions('verify_max_runs', null, null).map((o) => o.value)).toEqual([VERIFY_CUSTOM])
  })

  it('flowgate.v02test.0081: the fixed AI judgement count offers the verification count presets when the server sends none', () => {
    expect(cardSettingsVerifyOptions('ai_judge_runs', null, 5).map((o) => o.value)).toEqual(['1', '2', '3', '5', '10', VERIFY_CUSTOM])
  })
})

describe('검증 options — strings', () => {
  it('a refused value says it is out of range', () => {
    expect(CARD_SETTINGS_INVALID_REASONS).toContain('out_of_range')
    expect(cardSettingsFailureKey('invalid', 'out_of_range')).toBe('card_failure.invalid_reason.out_of_range')
  })

  it.each(['ko', 'en', 'ja'] as const)('%s has the entries, the hints and the refusal sentence', (locale) => {
    const m = messages[locale] as Record<string, any>
    expect(m.option.system_default).toBeUndefined()
    expect(m.option.custom).toBeTruthy()
    expect(m.verify.max_runs_hint).toBeTruthy()
    for (const hint of [m.verify.run_sec_hint, m.test_time.run_hint, m.time.time_limit_hint]) expect(hint).toContain('{value}')
    expect(m.verify.run_minutes_hint).toBeUndefined()
    expect(m.card_failure.invalid_reason.out_of_range).toBeTruthy()
    expect(m.count.times).toContain('{n}')
  })
})

describe('time hints — the default they show', () => {
  const i18n = prepareInspectorI18n()
  const HINT_FIELDS: Record<CardSettingsDurationField, string> = { verify_run_sec: '검증 1회', ai_judge_run_sec: 'AI 판정 1회', time_limit_sec: '카드 1회 실행' }
  const nodeWith = (defaults: Partial<Record<CardSettingsDurationField, number>>): CardSettingsFacts => ({
    cardKind: 'run', locked: false,
    fields: Object.fromEntries(Object.entries(defaults).map(([name, value]) => [name, { value: null, stored: false, default: value, choices: null }])),
  })
  function hintsFor(node: CardSettingsFacts | null) {
    i18n.global.locale.value = 'ko'
    const view: FieldView = { value: '', options: [], disabled: false, reason: null }
    const views = computed(() => Object.fromEntries(DURATION_FIELDS.map((field) => [field, view])) as unknown as Record<CardSettingsField, FieldView>)
    const { hintOf } = useSettingsFieldText(views, computed(() => 'run' as const), (key, params) => i18n.global.t(key, params ?? {}), (field) => cardSettingsDurationDefault(node, field))
    return Object.fromEntries(DURATION_FIELDS.map((field) => [field, hintOf(field)])) as Record<CardSettingsDurationField, string>
  }
  const minutesIn = (hint: string) => {
    const shown = /기본값 (?:(\d+)시간)? ?(?:(\d+)분)?/.exec(hint)!
    return Number(shown[1] ?? 0) * 60 + Number(shown[2] ?? 0)
  }

  it('without a server default: the contract defaults (검증 5분 · AI 판정 5분 · 카드 실행 4시간)', () => {
    const hints = hintsFor(null)
    for (const field of DURATION_FIELDS) {
      expect(hints[field]).toContain(HINT_FIELDS[field])
      expect(minutesIn(hints[field]) * 60, field).toBe(DURATION_DEFAULT[field])
    }
    expect(hints.verify_run_sec).toContain('기본값 5분')
    expect(hints.ai_judge_run_sec).toContain('기본값 5분')
    expect(hints.time_limit_sec).toContain('기본값 4시간')
  })

  it('the server default (the reader’s own default) is the one shown, and a change of it changes the hint', () => {
    const own = { verify_run_sec: 600, ai_judge_run_sec: 180, time_limit_sec: 5400 }
    const hints = hintsFor(nodeWith(own))
    for (const field of DURATION_FIELDS) expect(minutesIn(hints[field]) * 60, field).toBe(own[field])
    expect(hints.time_limit_sec).toContain('기본값 1시간 30분')
    expect(hintsFor(nodeWith({ verify_run_sec: 900 })).verify_run_sec).toContain('기본값 15분')
  })
})
