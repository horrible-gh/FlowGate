import { ref, type ComputedRef } from 'vue'
import {
  cardSettingsIsVerifyField,
  cardSettingsVerifyCustomValue,
  VERIFY_CUSTOM,
  VERIFY_RANGE,
  type CardSettingsField,
} from './cardSettingsModel'
import type { FieldView } from './useSettingsFieldText'

/** The settings tab's number box beside a verify option's custom entry (SettingsTab.vue's ⚙ window). */
export function useVerifyCustom(
  views: ComputedRef<Record<CardSettingsField, FieldView>>,
  onChange: (field: CardSettingsField, text: string) => void,
) {
  /**
   * flowgate.v02test.0053 0003-T (1-A): a 검증 option's 사용자 정의 — picking that entry of the combo opens a number box beside it
   * (the typed text per field, closed once a value is saved or another entry is picked). Only a whole number inside the
   * option's range is sent (count 1 or more, minutes 1..30); anything else keeps the box open, marked, and sends nothing.
   */
  const verifyCustom = ref<Partial<Record<CardSettingsField, string>>>({})
  const verifyCustomShown = (field: CardSettingsField) => cardSettingsIsVerifyField(field) && field in verifyCustom.value
  const verifyCustomText = (field: CardSettingsField) => verifyCustom.value[field] ?? ''
  const verifyCustomRange = (field: CardSettingsField): readonly [number, number | null] => (cardSettingsIsVerifyField(field) ? VERIFY_RANGE[field] : [0, 0])
  const verifyCustomInvalid = (field: CardSettingsField) => cardSettingsIsVerifyField(field) && verifyCustomText(field) !== '' && cardSettingsVerifyCustomValue(field, verifyCustomText(field)) === undefined
  /** The combo shows 사용자 정의 while its box is open, else the field's value. */
  const selectValue = (field: CardSettingsField) => (verifyCustomShown(field) ? VERIFY_CUSTOM : views.value[field].value)
  function closeVerifyCustom(field: CardSettingsField) {
    const next = { ...verifyCustom.value }
    delete next[field]
    verifyCustom.value = next
  }
  function onVerifyPick(field: CardSettingsField, text: string) {
    if (text === VERIFY_CUSTOM) {
      verifyCustom.value = { ...verifyCustom.value, [field]: views.value[field].value }
      return
    }
    closeVerifyCustom(field)
    onChange(field, text)
  }
  function onVerifyCustomInput(field: CardSettingsField, text: string) {
    verifyCustom.value = { ...verifyCustom.value, [field]: text }
  }
  function commitVerifyCustom(field: CardSettingsField) {
    if (!cardSettingsIsVerifyField(field) || !verifyCustomShown(field)) return
    const value = cardSettingsVerifyCustomValue(field, verifyCustomText(field))
    if (value === undefined) return
    closeVerifyCustom(field)
    onChange(field, String(value))
  }

  return {
    verifyCustom,
    verifyCustomShown,
    verifyCustomText,
    verifyCustomRange,
    verifyCustomInvalid,
    selectValue,
    onVerifyPick,
    onVerifyCustomInput,
    commitVerifyCustom,
  }
}
