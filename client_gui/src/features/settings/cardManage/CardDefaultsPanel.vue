<template>
  <!-- One tab of 「내 카드 관리」: a row per value, [↺] only on my own value (back to the system's). Saved at once. -->
  <div class="card-defaults-panel" data-test="card-defaults-panel" :data-tab="tab">
    <LoadingState v-if="state === 'loading'" :label="t('gui.common.loading')" />
    <ErrorState v-else-if="state === 'error' || !prefs" :title="t('gui.settings.errors.load_failed')">
      <template #action><Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button></template>
    </ErrorState>
    <div v-else class="fgs-rows card-defaults-rows">
      <div v-for="row in ROWS[tab]" :key="row.field" class="fgs-row card-run-row" :data-field="row.field" :data-mine="rowMine(row) ? 'true' : undefined">
        <div class="fgs-row-label"><strong>{{ rowLabel(row) }}</strong></div>
        <div class="fgs-row-ctrl">
          <InspectorDurationInput
            v-if="row.kind === 'time'"
            :model-value="prefs.effective[row.field]"
            :min="prefs.ranges[row.field][0]"
            :max="prefs.ranges[row.field][1]"
            :disabled="saving"
            :label="rowLabel(row)"
            :test-id="`card-run-${row.field}`"
            @update:model-value="(seconds: number) => set(row.field, seconds)"
          />
          <template v-else-if="row.kind === 'choice'">
            <Select
              v-if="prefs.exhausted"
              class="card-count-select"
              :model-value="prefs.exhausted.effective[row.field]"
              :options="exhaustedOptions"
              :disabled="saving"
              :aria-label="rowLabel(row)"
              :data-testid="`card-choice-${row.field}`"
              @update:model-value="(value: string) => setExhausted(row.field, value as CardRunExhaustedValue)"
            />
            <span v-else class="card-count-missing" data-testid="card-choice-unavailable">{{ t('gui.settings.card_run.unavailable') }}</span>
          </template>
          <template v-else-if="row.kind === 'count'">
            <template v-if="prefs.counts[row.field]">
              <Select
                class="card-count-select"
                :model-value="custom[row.field] !== undefined ? COUNT_CUSTOM : String(shown(row.field))"
                :options="optionsOf(row.field)"
                :disabled="saving"
                :aria-label="rowLabel(row)"
                :data-testid="`card-count-${row.field}`"
                @update:model-value="(value: string) => pick(row.field, value)"
              />
              <input
                v-if="custom[row.field] !== undefined"
                class="card-count-custom"
                type="number"
                inputmode="numeric"
                min="1"
                step="1"
                :value="custom[row.field]"
                :disabled="saving"
                :aria-label="rowLabel(row)"
                :aria-invalid="customInvalid(row.field) ? 'true' : undefined"
                :data-testid="`card-count-${row.field}-custom`"
                @input="(event: Event) => (custom[row.field] = (event.target as HTMLInputElement).value)"
                @keydown.enter.prevent="commitCustom(row.field)"
                @change="commitCustom(row.field)"
              />
            </template>
            <span v-else class="card-count-missing" data-testid="card-count-unavailable">{{ t('gui.settings.card_run.unavailable') }}</span>
          </template>
          <template v-else>
            <div v-if="ai" class="card-count-stepper" data-testid="card-count-repeat">
              <IconButton :label="t('gui.ai.providers.repeat_decrease')" variant="secondary" size="sm" :disabled="aiSaving || ai.repeat_count_max_effective <= ai.repeat_count_min" data-testid="card-count-repeat-decrease" @click="stepRepeat(-1)"><span aria-hidden="true">−</span></IconButton>
              <b aria-live="polite" data-testid="card-count-repeat-value">{{ ai.repeat_count_max_effective }}</b>
              <IconButton :label="t('gui.ai.providers.repeat_increase')" variant="secondary" size="sm" :disabled="aiSaving || ai.repeat_count_max_effective >= ai.repeat_count_hard_max" data-testid="card-count-repeat-increase" @click="stepRepeat(1)"><span aria-hidden="true">＋</span></IconButton>
            </div>
            <span v-else class="card-count-missing">{{ t('gui.settings.card_run.unavailable') }}</span>
          </template>
          <button
            v-if="rowMine(row)"
            type="button"
            class="card-run-reset"
            :disabled="row.kind === 'repeat' ? aiSaving : saving"
            :title="t('gui.settings.card_run.reset')"
            :aria-label="`${rowLabel(row)} · ${t('gui.settings.card_run.reset')}`"
            data-testid="card-run-reset"
            @click="resetRow(row)"
          >↺</button>
          <!-- a row without my value keeps [↺]'s room, so the controls of every row stand in one column. -->
          <span v-else class="card-run-reset-slot" aria-hidden="true" data-testid="card-run-reset-slot" />
        </div>
      </div>
    </div>
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import IconButton from '@/components/ui/IconButton.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import Select, { type SelectOption } from '@/components/ui/Select.vue'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import InspectorDurationInput from '@/features/designer/inspector/parts/InspectorDurationInput.vue'
import { useMyAiPreferences } from '@shared/myAiPreferences'
import {
  CARD_RUN_EXHAUSTED_CHOICES, cardRunCountAccepted, useMyCardRunDefaults,
  type CardRunCountField, type CardRunDefaultsField, type CardRunExhaustedField, type CardRunExhaustedValue,
} from '@shared/myCardRunDefaults'
import '../settings.css'
import { getCardRunDefaults, getMyAiPreferences, saveCardRunDefaults, saveMyAiPreferences } from '../meApi'
import type { CardManageTab } from './cardManageWindow'

defineProps<{ tab: CardManageTab }>()

type Row =
  | { kind: 'time'; field: CardRunDefaultsField }
  | { kind: 'count'; field: CardRunCountField }
  | { kind: 'repeat'; field: 'repeat_count_max' }
  | { kind: 'choice'; field: CardRunExhaustedField }

/** The rows of each tab, in screen order. 「검수 횟수 소진 시」 last on 작업 and 테스트 (system: work goes on, test stops). */
const ROWS: Readonly<Record<CardManageTab, readonly Row[]>> = {
  basic: [{ kind: 'count', field: 'review_count' }, { kind: 'repeat', field: 'repeat_count_max' }],
  work: [
    { kind: 'time', field: 'time_limit_sec' },
    { kind: 'count', field: 'verify_max_runs' },
    { kind: 'time', field: 'verify_run_sec' },
    { kind: 'count', field: 'restart' },
    { kind: 'choice', field: 'after_review_exhausted_run' },
  ],
  test: [
    { kind: 'time', field: 'code_case_timeout_sec' },
    { kind: 'time', field: 'ai_judge_run_sec' },
    { kind: 'count', field: 'review_count_test' },
    { kind: 'choice', field: 'after_review_exhausted_test' },
  ],
}

/** 「사용자 정의」 opens a number input. Only the resulting count goes to the server. */
const COUNT_CUSTOM = '__custom'
/** The card settings' presets, when the server sends no choices. */
const COUNT_PRESETS: readonly number[] = [1, 2, 3, 5, 10]

const { t } = useI18n()
const toasts = ref<ToastHostItem[]>([])
function pushToast(message: string, tone: ToastHostItem['tone'] = 'danger'): void {
  toasts.value = [...toasts.value, { id: `card-defaults-${Date.now()}-${Math.random()}`, message, tone, duration: 3500 }]
}
function dismissToast(id: string | number): void {
  toasts.value = toasts.value.filter((item) => item.id !== id)
}
const saveError = (err: unknown) => pushToast(err instanceof Error && err.message ? err.message : t('gui.settings.self.errors.save_failed'))

const { prefs, state, saving, load, set, setExhausted, reset, dispose } = useMyCardRunDefaults({ fetch: getCardRunDefaults, save: saveCardRunDefaults, onSaveError: saveError })
const aiPrefs = useMyAiPreferences({ fetch: getMyAiPreferences, save: saveMyAiPreferences, onSaveError: saveError })
const { prefs: ai, saving: aiSaving, stepRepeat, resetRepeat } = aiPrefs

const rowLabel = (row: Row) => t(`gui.settings.card_run.${row.kind === 'repeat' ? 'repeat_max' : row.field}`)
/** The row has my own value (not the system's). */
function rowMine(row: Row): boolean {
  if (row.kind === 'repeat') return ai.value?.repeat_count_max != null
  if (row.kind === 'choice') return prefs.value?.exhausted?.values[row.field] != null
  return prefs.value?.values[row.field] != null
}

const exhaustedOptions = computed<SelectOption[]>(() => CARD_RUN_EXHAUSTED_CHOICES.map((value) => ({ value, label: t(`gui.settings.card_run.exhausted.${value}`) })))
function resetRow(row: Row): void {
  if (row.kind === 'repeat') resetRepeat()
  else reset(row.field)
}

/** The combo's value: my saved value (marked when it is outside the choices), else the applied one. */
function shown(field: CardRunCountField): number {
  const p = prefs.value
  return p ? p.values[field] ?? p.effective[field] : 0
}

/** The value -1 means 「끝날 때까지」 for restart and 「통과할 때까지」 for review. Zero means 「안 함」. */
function countText(field: CardRunCountField, n: number): string {
  if (n === -1 && field !== 'verify_max_runs') return t(`gui.settings.card_run.count.${field === 'restart' ? 'until_done' : 'until_pass'}`)
  return t(n === 0 ? 'gui.settings.card_run.count.none' : 'gui.settings.card_run.count.times', { n })
}

/** Keep out-of-range restart and review choices visible. Self-checks also allow a custom count. */
function optionsOf(field: CardRunCountField): SelectOption[] {
  const p = prefs.value
  if (!p) return []
  const current = shown(field)
  if (field !== 'verify_max_runs') {
    const options = p.choices[field].map((n) => ({ value: String(n), label: countText(field, n) }))
    if (!p.choices[field].includes(current)) options.push({ value: String(current), label: t('gui.settings.card_run.count.out_of_range', { n: current }) })
    return options
  }
  const presets = p.choices[field].length ? p.choices[field] : COUNT_PRESETS
  const listed = presets.includes(current) ? [...presets] : [...presets, current].sort((a, b) => a - b)
  return [...listed.map((n) => ({ value: String(n), label: countText(field, n) })), { value: COUNT_CUSTOM, label: t('gui.settings.card_run.count.custom') }]
}

/** A field has an entry only while its custom count input is open. */
const custom = reactive<Partial<Record<CardRunCountField, string>>>({})
function pick(field: CardRunCountField, value: string): void {
  if (value === COUNT_CUSTOM) { custom[field] = prefs.value ? String(shown(field)) : ''; return }
  delete custom[field]
  set(field, Number(value))
}
const customValue = (field: CardRunCountField): number | null => {
  const text = (custom[field] ?? '').trim()
  return /^[0-9]+$/.test(text) && prefs.value && cardRunCountAccepted(prefs.value, field, Number(text)) ? Number(text) : null
}
const customInvalid = (field: CardRunCountField) => custom[field] !== undefined && customValue(field) === null
function commitCustom(field: CardRunCountField): void {
  const value = customValue(field)
  if (value === null) return
  delete custom[field]
  set(field, value)
}

// The result review and restart choices go up to my limit: read them again once a change of it is answered.
// A read that comes back while a value here is being saved is made again after that save (useMyCardRunDefaults),
// so a save answered late cannot leave the choices from before the limit changed.
watch(aiSaving, (busy, was) => { if (was && !busy) void load() })

onMounted(() => { void load(); void aiPrefs.load() })
onBeforeUnmount(() => { dispose(); aiPrefs.dispose() })
</script>

<style scoped>
.card-defaults-rows { border: 0; border-radius: 0; background: transparent; }
.card-run-row { min-height: 0; gap: 12px; padding: 6px 2px; border-bottom: 0; }
.card-run-row .fgs-row-label { overflow-wrap: anywhere; }
/* the controls and [↺] keep their width at any window width (settings.css caps the controls at 60%). */
.card-run-row .fgs-row-ctrl { flex-wrap: nowrap; max-width: none; }
/* the number box takes the unit box's height and font size (the shared input's own 12px is for the Inspector). */
.card-run-row :deep(.inspector-duration-amount) { height: var(--fg2-control-h-md, 36px); font-size: var(--fg2-control-font-size, 13px); }
/* [↺] and the empty room kept for it on a row without my value take the same width. */
.card-run-reset, .card-run-reset-slot { box-sizing: border-box; flex: 0 0 26px; width: 26px; }
.card-run-reset {
  font: inherit; font-size: 12px; line-height: 1; color: var(--fg2-accent, #7fb0ff); background: transparent; cursor: pointer;
  border: 1px solid var(--fg2-theme-line-strong, #2a3a52); border-radius: var(--fg2-theme-r, 5px); padding: 3px 0; text-align: center;
}
.card-run-reset-slot { display: inline-block; }
.card-run-reset:disabled { opacity: 0.5; cursor: default; }
.card-count-select { width: 132px; }
.card-count-custom { width: 64px; font: inherit; font-size: 12px; color: var(--fg2-theme-text, #dbe6f3); background: var(--fg2-field, #0d2035); border: 1px solid var(--fg2-field-line, #2a3a52); border-radius: var(--fg2-theme-r, 6px); padding: 4px 6px; }
.card-count-custom[aria-invalid='true'] { border-color: var(--fg2-theme-danger, #e06c75); }
.card-count-stepper { display: inline-flex; align-items: center; gap: 8px; }
.card-count-missing { color: var(--fg2-theme-muted, #94a8c0); font-size: 12px; }
</style>
