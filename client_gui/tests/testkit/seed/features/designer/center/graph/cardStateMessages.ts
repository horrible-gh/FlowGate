// Prepares the shared i18n instance with the app texts and the registered Inspector feature texts for the card state specs.
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'

/** App strings plus every registered feature's strings on the shared i18n instance; the locale is ko. */
export function prepareCardMessages(): typeof i18n {
  registerAppMessages(i18n)
  installInspectorFeatureMessages()
  i18n.global.locale.value = 'ko'
  return i18n
}
