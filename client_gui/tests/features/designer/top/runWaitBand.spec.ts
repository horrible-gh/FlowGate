// A run left by a no-op waiting for a person's intervention: the run band keeps the needs_intervention reason with the
// warning tone, the waiting-for-confirmation reason stays neutral, and the run and next-step commands stay open on it.
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { ALL_MENU_TARGETS, isMenuCommandEnabled, runBandTone, runBandView } from '@/features/designer/top/designerTop'

registerAppMessages(i18n)
const t = (key: string) => String(i18n.global.t(key))

describe('the run band and the menus for a run waiting for intervention', () => {
  beforeEach(() => { i18n.global.locale.value = 'ko' })

  it('needs_intervention: the band reason is kept, tone warning; waiting_confirm stays neutral', () => {
    const facts = { status: 'idle', idleReason: 'needs_intervention' }
    expect(runBandView(facts)?.idleReason).toBe('needs_intervention')
    expect(runBandTone(runBandView(facts)!)).toBe('warning')
    expect(runBandTone(runBandView({ status: 'idle', idleReason: 'waiting_confirm' })!)).toBe('neutral')
    expect(runBandTone(runBandView({ ...facts })!)).toBe('warning')               // read again from the same run
  })

  it.each([['ko', '개입 필요', '확인 대기'], ['en', 'Intervention needed', 'Waiting for confirmation'], ['ja', '介入が必要', '確認待ち']] as const)(
    'the band words (%s)', (locale, intervention, confirm) => {
      i18n.global.locale.value = locale
      expect(t('gui.designer.top.run_idle_reasons.needs_intervention')).toBe(intervention)
      expect(t('gui.designer.top.run_idle_reasons.waiting_confirm')).toBe(confirm)
    })

  it('run.next and run.all stay open on an idle run waiting for intervention', () => {
    expect(isMenuCommandEnabled('run.next', 'idle', ALL_MENU_TARGETS)).toBe(true)
    expect(isMenuCommandEnabled('run.all', 'idle', ALL_MENU_TARGETS)).toBe(true)
  })
})
