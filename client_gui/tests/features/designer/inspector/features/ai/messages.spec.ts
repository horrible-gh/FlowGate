import { describe, expect, it } from 'vitest'
import aiMessages from '@/features/designer/inspector/features/ai/messages'
import roleMessages from '@/features/ai/roles/messages'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import { CARD_STATE_KEYS } from '@/features/designer/center/graph/cardStateView'

describe('AI messages', () => {
  it('words every card state in the three languages, the three wait states in Korean as the screen shows them', () => {
    for (const language of [ko, en, ja]) {
      for (const key of CARD_STATE_KEYS) expect(typeof language.designer.center.card_states[key]).toBe('string')
    }
    expect(ko.designer.center.card_states).toMatchObject({ manual_write_wait: '수동 작성 대기', ai_setup_required: 'AI 설정 필요', ai_unavailable: 'AI 사용 불가' })
  })

  it.each([['inspector AI', aiMessages], ['AI role', roleMessages]] as const)('%s messages have the same keys in Korean, English and Japanese', (_name, messages) => {
    expect(Object.keys(messages.ko).sort()).toEqual(Object.keys(messages.en).sort())
    expect(Object.keys(messages.ko).sort()).toEqual(Object.keys(messages.ja).sort())
  })
})
