import { useI18n } from 'vue-i18n'

// Mobile screen strings, registered per part: each screen or pane keeps its own ko / en / ja strings in its own file
// and merges them under `gui.mobile.<part>`, so parts written at the same time never edit one shared language file.

export type MobileLocale = 'ko' | 'en' | 'ja'
export type MobileMessages = Record<MobileLocale, Record<string, unknown>>
export type MobileText = (key: string, params?: Record<string, unknown>) => string

interface MessageTarget {
  mergeLocaleMessage(locale: string, message: Record<string, unknown>): void
}

const LOCALES: readonly MobileLocale[] = ['ko', 'en', 'ja']

/** Merges `messages` under `gui.mobile.<part>` (merging again is harmless) and returns `t` for that part. */
export function useMobileMessages(part: string, messages: MobileMessages): MobileText {
  const composer = useI18n({ useScope: 'global' })
  const target: MessageTarget = composer
  for (const locale of LOCALES) target.mergeLocaleMessage(locale, { gui: { mobile: { [part]: messages[locale] } } })
  return (key, params) => (params ? composer.t(`gui.mobile.${part}.${key}`, params) : composer.t(`gui.mobile.${part}.${key}`))
}
