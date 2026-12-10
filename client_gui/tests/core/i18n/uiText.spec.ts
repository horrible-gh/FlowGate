import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { failureText, renderUiText, uiKey, uiRaw } from '@/core/i18n/uiText'

registerAppMessages(i18n)
const setLocale = (locale: 'ko' | 'ja' | 'en') => { i18n.global.locale.value = locale }
const t = (key: string, params?: Record<string, unknown>) => String(params ? i18n.global.t(key, params) : i18n.global.t(key))

describe('the UI message model', () => {
  it('renders a key in the current language and a raw string as it came', () => {
    setLocale('ko')
    const key = uiKey('gui.project.dialog.created_toast', { name: '가나다' })
    expect(renderUiText(t, key)).toBe('가나다 프로젝트를 생성했습니다.')
    setLocale('en')
    expect(renderUiText(t, key)).toBe('Created project 가나다.')
    expect(renderUiText(t, uiRaw('서버 원문'))).toBe('서버 원문')
    expect(renderUiText(t, null)).toBe('')
  })

  it('takes an Error message as the server words, an empty one as the localized fallback', () => {
    expect(failureText(new Error('중복된 ID'), 'gui.project.create.failed')).toEqual({ raw: '중복된 ID' })
    expect(failureText(new Error(''), 'gui.project.create.failed')).toEqual({ key: 'gui.project.create.failed' })
    expect(failureText('not an error', 'gui.project.create.failed')).toEqual({ key: 'gui.project.create.failed' })
  })
})
