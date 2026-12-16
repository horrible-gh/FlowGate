import type { ComputedRef } from 'vue'
import { durationParts } from '../../parts/durationModel'
import { AI_ADVANCED_FIELDS } from './cardRolesModel'
import type { CardSettingsDurationField, CardSettingsField } from './cardSettingsModel'
import { visibleReviewCountOptions } from '@shared/utils/reviewCountChoices'
import type { SettingsOption } from './settingsModel'

/** One field as the settings tab draws it. */
export interface FieldView {
  readonly value: string
  readonly options: readonly SettingsOption[]
  readonly disabled: boolean
  /** Why it is off (message key), or null. */
  readonly reason: string | null
}

type Translate = (key: string, params?: Record<string, unknown>) => string

const k = (key: string) => `gui.inspector.settings.${key}`
const runKey = (key: string) => `gui.designer.inspector.run_settings.${key}`

/** The settings tab's field texts (SettingsTab.vue): option labels, field labels, select options and label tooltips. */
export function useSettingsFieldText(
  views: ComputedRef<Record<CardSettingsField, FieldView>>,
  kind: ComputedRef<'run' | 'test' | 'plan'>,
  t: Translate,
  durationDefault: (field: CardSettingsDurationField) => number,
) {
  const labelOf = (option: SettingsOption) => option.label ?? t(k(option.key ?? ''), option.params)
  const durationHint = (key: string, field: CardSettingsDurationField) =>
    t(k(key), { value: durationParts(durationDefault(field)).map(([n, part]) => t(runKey(`duration.part_${part}`), { n })).join(' ') })

  function fieldLabel(field: CardSettingsField): string {
    return field === 'after_review_exhausted' ? t(k('after_review_exhausted.label')) : t(runKey(field))
  }

  const isInstructionReview = (field: CardSettingsField) => (AI_ADVANCED_FIELDS.instructionReview as readonly string[]).includes(field)
  function advancedLabel(field: CardSettingsField): string {
    return isInstructionReview(field) ? t(`gui.inspector.ai.${field}`) : fieldLabel(field)
  }

  /** a WP card's review count says how a person's WP is reviewed (once per submission). */
  function planHint(name: string): string | null {
    return kind.value === 'plan' && name === 'review_count' ? t(k('plan.review_count_hint')) : null
  }

  /**
   * a select's options on the AI tab. the earlier change B: the two review counts offer the
   * server's choices up to its effective maximum (Off · 1 time … n times), without "until it passes" (-1); a stored value
   * outside them stays shown so nothing is changed by opening the card.
   */
  function optionsOf(field: CardSettingsField) {
    const view = views.value[field]
    const counted = field === 'review_count' || field === 'instruction_review_count' || field === 'case_review_count'
    return (counted ? visibleReviewCountOptions(view.options, view.value) : view.options)
      .map(option => ({ value: option.value, label: labelOf(option) }))
  }

  /**
   * Why the field is off (its label's tooltip), or the WP card's review count tooltip. What
   * when the review limit is exhausted does (for the chosen value) and that instruction review follows it are their labels' tooltips — never a line
   * drawn in the ⚙ window.
   */
  function hintOf(field: CardSettingsField): string | null {
    const reason = views.value[field].reason
    if (reason) return t(k(reason))
    if (field === 'after_review_exhausted') return t(k(`after_review_exhausted.${views.value.after_review_exhausted.value === 'stop' ? 'stop' : 'continue'}_hint`))
    if (field === 'instruction_review_count') return t(k('after_review_exhausted.instruction_hint'))
    if (field === 'verify_max_runs') return t(k('verify.max_runs_hint'))
    if (field === 'verify_run_sec') return durationHint('verify.run_sec_hint', field)
    if (field === 'time_limit_sec') return durationHint('time.time_limit_hint', field)
    if (field === 'ai_judge_mode') return t(k(`test_time.mode_${views.value.ai_judge_mode.value === 'fixed' ? 'fixed' : 'case_count'}_hint`))
    if (field === 'auto_case_timeout_sec') return durationHint('test_time.code_run_hint', field)
    if (field === 'ai_judge_run_sec') return durationHint('test_time.run_hint', field)
    if (field === 'ai_judge_runs') return t(k('test_time.runs_hint'))
    return field === 'review_count' ? planHint('review_count') : null
  }

  return { labelOf, fieldLabel, isInstructionReview, advancedLabel, planHint, optionsOf, hintOf }
}
