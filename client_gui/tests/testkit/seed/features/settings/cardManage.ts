import { CARD_RUN_RANGES, CARD_RUN_SYSTEM_DEFAULTS, CARD_RUN_COUNT_SYSTEM_DEFAULTS, CARD_RUN_EXHAUSTED_SYSTEM_DEFAULTS } from '@shared/myCardRunDefaults'

export const basePrefs = {
  title_provider: 'executor', title_provider_effective: 'executor',
  repeat_count_max: null, repeat_count_max_effective: 5, repeat_count_default: 5, repeat_count_min: 1, repeat_count_hard_max: 30,
}
export const system = { ...CARD_RUN_SYSTEM_DEFAULTS, ...CARD_RUN_COUNT_SYSTEM_DEFAULTS, review_count: 0, ...CARD_RUN_EXHAUSTED_SYSTEM_DEFAULTS }
export const defaults = {
  system, effective: system, ranges: CARD_RUN_RANGES, values: Object.fromEntries(Object.keys(system).map((key) => [key, null])),
  choices: {
    restart: [-1, 0, 1, 2, 3, 4, 5], verify_max_runs: [1, 2, 3, 5, 10], review_count: [-1, 0, 1, 2, 3, 4, 5], review_count_test: [-1, 0, 1, 2, 3, 4, 5],
    after_review_exhausted_run: ['continue', 'stop'], after_review_exhausted_test: ['continue', 'stop'],
  },
}
