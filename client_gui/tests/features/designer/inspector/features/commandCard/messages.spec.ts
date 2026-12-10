import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import messages from '@/features/designer/inspector/features/commandCard/messages'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const LOCALES = ['ko', 'en', 'ja'] as const
const textsOf = (locale: (typeof LOCALES)[number], group: string) => (messages[locale] as unknown as Record<string, Record<string, string>>)[group]!

describe('command card messages', () => {
  it('words the badges, the line summaries and the empty states, and keeps none of the removed summary texts', () => {
    for (const locale of LOCALES) {
      for (const key of ['running', 'succeeded', 'partial', 'failed', 'interrupted']) expect(textsOf(locale, 'badge')[key]).toBeTruthy()
      expect(textsOf(locale, 'commands').summary_one).toBeUndefined()
      expect(textsOf(locale, 'runs').summary).toBeUndefined()
      expect(textsOf(locale, 'runs').summary_took).toBeUndefined()
    }
    installInspectorFeatureMessages()
    i18n.global.locale.value = 'ko'
    const t = (key: string, params: Record<string, unknown> = {}) => i18n.global.t(`gui.inspector.commandCard.${key}`, params)
    expect(t('commands.summary', { count: 2 })).toBe('2개')
    expect(t('commands.empty')).toBe('비어 있음')
    expect(t('badge.succeeded', { succeeded: 2, total: 2 })).toBe('성공 2/2')
    expect(t('badge.running')).toBe('실행 중')
    expect(t('badge.failed', { succeeded: 1, total: 2 })).toBe('실패 1/2')
    expect(t('runs.empty')).toBe('아직 실행 안 함')
  })

  it('words every refusal in the three languages', () => {
    for (const locale of LOCALES) {
      for (const key of ['commands_running', 'commands_changed', 'forbidden', 'invalid', 'network', 'other']) expect(textsOf(locale, 'failure')[key]).toBeTruthy()
    }
  })

  it('words the work folder note in full and keeps the reason in every language', () => {
    for (const locale of LOCALES) expect(textsOf(locale, 'window').output_worktree).toContain('{reason}')
    installInspectorFeatureMessages()
    i18n.global.locale.value = 'ko'
    expect(i18n.global.t('gui.inspector.commandCard.window.output_worktree', { reason: 'git_unavailable' })).toBe('작업 폴더를 준비하지 못해 실행하지 않았습니다. (사유: git_unavailable)')
  })

  it('keeps field names, buttons, an error line and the work folder placeholder in the windows and no guidance text', () => {
    for (const locale of LOCALES) {
      const windowTexts = textsOf(locale, 'window')
      for (const gone of ['notice_lead', 'notice', 'none', 'pick', 'field_command_hint', 'field_cwd_hint', 'output_note']) expect(windowTexts[gone]).toBeUndefined()
      expect(windowTexts.field_cwd_placeholder).toBeTruthy()
      // The empty lines say so in words, not a dash.
      expect(textsOf(locale, 'commands').empty).not.toBe('—')
      expect(textsOf(locale, 'runs').empty).not.toBe('—')
    }
  })
})
