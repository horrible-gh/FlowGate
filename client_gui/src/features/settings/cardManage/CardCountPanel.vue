<template>
  <!-- 「횟수」: my defaults of the three counts a new card copies (rows as on 「실행 시간」: yellow dot and [↺] on my own value,
       the system value beside, saved at once), the role group's review count (read-only) and my maximum repeat count. -->
  <div class="card-count-panel" data-test="card-count-panel">
    <LoadingState v-if="state === 'loading'" :label="t('gui.common.loading')" />
    <ErrorState v-else-if="state === 'error' || !prefs" :title="t('gui.settings.errors.load_failed')">
      <template #action><Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button></template>
    </ErrorState>
    <CardRunApplyPreview v-else-if="applying" :effective="prefs.effective" :fields="CARD_RUN_COUNT_FIELDS" :flow-id="flowId ?? null" @close="applying = false" @applied="onApplied" />
    <template v-else>
      <div class="fgs-sec">
        <div class="fgs-rows">
          <div v-for="field in CARD_RUN_COUNT_FIELDS" :key="field" class="fgs-row card-run-row" :class="{ 'is-mine': mine(field) }" :data-field="field" :data-mine="mine(field) ? 'true' : undefined">
            <div class="fgs-row-label">
              <strong>{{ t(`gui.settings.card_run.${field}`) }}<span v-if="mine(field)" class="card-run-dot" :title="t('gui.settings.card_run.changed')" data-testid="card-run-dot" /></strong>
            </div>
            <div class="fgs-row-ctrl">
              <template v-if="prefs.counts">
                <Select
                  class="card-count-select"
                  :model-value="custom[field] !== undefined ? COUNT_CUSTOM : String(shown(field))"
                  :options="optionsOf(field)"
                  :disabled="saving"
                  :aria-label="t(`gui.settings.card_run.${field}`)"
                  :data-testid="`card-count-${field}`"
                  @update:model-value="(value: string) => pick(field, value)"
                />
                <input
                  v-if="custom[field] !== undefined"
                  class="card-count-custom"
                  type="number"
                  inputmode="numeric"
                  min="1"
                  step="1"
                  :value="custom[field]"
                  :disabled="saving"
                  :aria-label="t(`gui.settings.card_run.${field}`)"
                  :aria-invalid="customInvalid(field) ? 'true' : undefined"
                  :data-testid="`card-count-${field}-custom`"
                  @input="(event: Event) => (custom[field] = (event.target as HTMLInputElement).value)"
                  @keydown.enter.prevent="commitCustom(field)"
                  @change="commitCustom(field)"
                />
                <span v-if="overridden(field)" class="card-count-applied" data-testid="card-count-applied">{{ t('gui.settings.card_run.applied', { value: countText(field, prefs.effective[field]) }) }}</span>
                <span class="card-run-system" data-testid="card-run-system">{{ t('gui.settings.card_run.system', { value: countText(field, prefs.system[field]) }) }}</span>
                <button
                  v-if="mine(field)"
                  type="button"
                  class="card-run-reset"
                  :disabled="saving"
                  :title="t('gui.settings.card_run.reset')"
                  :aria-label="`${t(`gui.settings.card_run.${field}`)} · ${t('gui.settings.card_run.reset')}`"
                  data-testid="card-run-reset"
                  @click="reset(field)"
                >↺</button>
                <span v-else class="card-run-reset-slot" aria-hidden="true" />
              </template>
              <span v-else class="card-count-missing" data-testid="card-count-unavailable">{{ t('gui.settings.card_run.unavailable') }}</span>
            </div>
          </div>

          <!-- the role group's review count: shown only; it is changed on AI management › AI groups. -->
          <div class="fgs-row card-run-row" data-field="review_count">
            <div class="fgs-row-label"><strong>{{ t('gui.settings.card_run.review_count') }}</strong></div>
            <div class="fgs-row-ctrl">
              <span class="card-count-review" data-testid="card-count-review">{{ reviewText }}</span>
              <Button variant="secondary" size="sm" data-testid="card-count-review-open" @click="openAiGroups">{{ t('gui.settings.card_run.review_open') }}</Button>
            </div>
          </div>

          <!-- maximum repeat count: my own value of /me/ai-preferences (moved here from AI management › Other settings). -->
          <div class="fgs-row card-run-row" :class="{ 'is-mine': repeatMine }" data-field="repeat_count_max" :data-mine="repeatMine ? 'true' : undefined">
            <div class="fgs-row-label">
              <strong>{{ t('gui.ai.providers.repeat_max') }}<span v-if="repeatMine" class="card-run-dot" :title="t('gui.settings.card_run.changed')" data-testid="card-run-dot" /></strong>
            </div>
            <div class="fgs-row-ctrl">
              <template v-if="ai">
                <div class="card-count-stepper" data-testid="card-count-repeat">
                  <IconButton :label="t('gui.ai.providers.repeat_decrease')" variant="secondary" size="sm" :disabled="aiSaving || ai.repeat_count_max_effective <= ai.repeat_count_min" data-testid="card-count-repeat-decrease" @click="stepRepeat(-1)"><span aria-hidden="true">−</span></IconButton>
                  <b aria-live="polite" data-testid="card-count-repeat-value">{{ ai.repeat_count_max_effective }}</b>
                  <IconButton :label="t('gui.ai.providers.repeat_increase')" variant="secondary" size="sm" :disabled="aiSaving || ai.repeat_count_max_effective >= ai.repeat_count_hard_max" data-testid="card-count-repeat-increase" @click="stepRepeat(1)"><span aria-hidden="true">＋</span></IconButton>
                </div>
                <span class="card-run-system" data-testid="card-run-system">{{ t('gui.settings.card_run.system', { value: ai.repeat_count_default }) }}</span>
                <button
                  v-if="repeatMine"
                  type="button"
                  class="card-run-reset"
                  :disabled="aiSaving"
                  :title="t('gui.settings.card_run.reset')"
                  :aria-label="`${t('gui.ai.providers.repeat_max')} · ${t('gui.settings.card_run.reset')}`"
                  data-testid="card-run-reset"
                  @click="resetRepeat"
                >↺</button>
                <span v-else class="card-run-reset-slot" aria-hidden="true" />
              </template>
              <span v-else class="card-count-missing">{{ t('gui.settings.card_run.unavailable') }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="card-run-foot">
        <span class="card-run-note" data-testid="card-run-note">{{ t('gui.settings.card_run.note') }}</span>
        <Button variant="secondary" size="sm" :disabled="saving || !prefs.counts" data-testid="card-run-apply-open" @click="applying = true">{{ t('gui.settings.card_run.apply_open') }}</Button>
      </div>
    </template>
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import IconButton from '@/components/ui/IconButton.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import Select, { type SelectOption } from '@/components/ui/Select.vue'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import { useMyAiPreferences } from '@shared/myAiPreferences'
import { CARD_RUN_COUNT_FIELDS, cardRunCountAccepted, useMyCardRunDefaults, type CardRunCountField } from '@shared/myCardRunDefaults'
import '../settings.css'
import { getCardRunDefaults, getMyAiPreferences, saveCardRunDefaults, saveMyAiPreferences } from '../meApi'
import CardRunApplyPreview from './CardRunApplyPreview.vue'

// flowId: the Flow open in the Designer, for 「지금 열린 Flow만」.
defineProps<{ flowId?: string | null }>()

/** The combo's 「직접 입력」 entry: it opens the number box and is never sent. */
const COUNT_CUSTOM = '__custom'
/** The card settings' presets, when the server sends no choices. */
const COUNT_PRESETS: readonly number[] = [1, 2, 3, 5, 10]

const { t } = useI18n()
const router = useRouter()
const toasts = ref<ToastHostItem[]>([])
function pushToast(message: string, tone: ToastHostItem['tone'] = 'danger'): void {
  toasts.value = [...toasts.value, { id: `card-count-${Date.now()}-${Math.random()}`, message, tone, duration: 3500 }]
}
function dismissToast(id: string | number): void {
  toasts.value = toasts.value.filter((item) => item.id !== id)
}
const saveError = (err: unknown) => pushToast(err instanceof Error && err.message ? err.message : t('gui.settings.self.errors.save_failed'))

const { prefs, state, saving, load, set, reset, dispose } = useMyCardRunDefaults({ fetch: getCardRunDefaults, save: saveCardRunDefaults, onSaveError: saveError })
const aiPrefs = useMyAiPreferences({ fetch: getMyAiPreferences, save: saveMyAiPreferences, onSaveError: saveError })
const { prefs: ai, saving: aiSaving, stepRepeat, resetRepeat } = aiPrefs

const applying = ref(false)
function onApplied(cards: number): void {
  pushToast(t('gui.settings.card_run.apply.applied', { n: cards }), 'success')
}

const mine = (field: CardRunCountField) => prefs.value?.values[field] != null
const repeatMine = computed(() => ai.value?.repeat_count_max != null)
/**
 * The combo's value: my saved value, else the applied one. `effective` is my value moved inside the limits (restart is
 * capped by my maximum repeat count), so it can differ from what is saved: the saved value stays shown (marked when it
 * is outside the choices) and the applied value is shown beside it, so a lowered limit hides nothing that comes back later.
 */
function shown(field: CardRunCountField): number {
  const p = prefs.value
  return p ? p.values[field] ?? p.effective[field] : 0
}
/** My saved value is not what applies now (e.g. restart 5 while my maximum repeat count is 2). */
function overridden(field: CardRunCountField): boolean {
  const p = prefs.value
  return !!p && p.values[field] != null && p.values[field] !== p.effective[field]
}

/** Use the card settings labels for restart values -1 (「끝날 때까지」) and 0 (「안 함」). */
function countText(field: CardRunCountField, n: number): string {
  if (field === 'restart' && n === -1) return t('gui.settings.card_run.count.until_done')
  return t(n === 0 ? 'gui.settings.card_run.count.none' : 'gui.settings.card_run.count.times', { n })
}

/** restart: the server's choices (my saved value outside them stays shown, marked); the other two: presets, my value, 「직접 입력」. */
function optionsOf(field: CardRunCountField): SelectOption[] {
  const p = prefs.value
  if (!p) return []
  const current = shown(field)
  if (field === 'restart') {
    const options = p.choices.restart.map((n) => ({ value: String(n), label: countText(field, n) }))
    if (!p.choices.restart.includes(current)) options.push({ value: String(current), label: t('gui.settings.card_run.count.out_of_range', { n: current }) })
    return options
  }
  const presets = p.choices[field].length ? p.choices[field] : COUNT_PRESETS
  const listed = presets.includes(current) ? [...presets] : [...presets, current].sort((a, b) => a - b)
  return [...listed.map((n) => ({ value: String(n), label: countText(field, n) })), { value: COUNT_CUSTOM, label: t('gui.settings.card_run.count.custom') }]
}

/** The number box of 「직접 입력」, per field (absent = closed). */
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

const reviewText = computed(() => {
  const review = prefs.value?.review_count
  if (!review) return t('gui.settings.card_run.review_none')
  const rows = review.rows.map((row) => `${row.type_key === 'common' ? t('gui.settings.card_run.review_common') : row.type_key} ${row.effective_review_count === -1 ? t('gui.settings.card_run.count.until_pass') : countText('verify_max_runs', row.effective_review_count)}`)
  return [review.group_name, ...rows].filter(Boolean).join(' · ')
})
function openAiGroups(): void {
  void router.push({ name: 'ai', query: { tab: 'groups' } })
}

// The restart choices go up to my maximum repeat count: read them again once a change of it is answered.
watch(aiSaving, (busy, was) => { if (was && !busy) void load() })

onMounted(() => { void load(); void aiPrefs.load() })
onBeforeUnmount(() => { dispose(); aiPrefs.dispose() })
</script>

<style scoped>
.card-run-row .fgs-row-ctrl { flex-wrap: nowrap; }
.card-run-dot { width: 7px; height: 7px; border-radius: 50%; background: #f0a23a; display: inline-block; flex: 0 0 7px; }
.card-run-system { color: #94a8c0; font-size: 12px; white-space: nowrap; min-width: 72px; }
.card-run-reset, .card-run-reset-slot { box-sizing: border-box; flex: 0 0 26px; width: 26px; }
.card-run-reset {
  font: inherit; font-size: 12px; line-height: 1; color: #7fb0ff; background: transparent; cursor: pointer;
  border: 1px solid #2a3a52; border-radius: 5px; padding: 3px 0; text-align: center;
}
.card-run-reset-slot { display: inline-block; }
.card-run-reset:disabled { opacity: 0.5; cursor: default; }
.card-run-foot { display: flex; align-items: center; gap: 10px; margin-top: 14px; }
.card-run-note { flex: 1; min-width: 0; color: #94a8c0; font-size: 12px; }
.card-count-select { width: 132px; }
.card-count-custom { width: 64px; font: inherit; font-size: 12px; color: #dbe6f3; background: #0d2035; border: 1px solid #2a3a52; border-radius: 6px; padding: 4px 6px; }
.card-count-custom[aria-invalid='true'] { border-color: #e06c75; }
.card-count-stepper { display: inline-flex; align-items: center; gap: 8px; }
.card-count-review { color: #c9d7e8; font-size: 12px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.card-count-missing { color: #94a8c0; font-size: 12px; }
.card-count-applied { color: #f0a23a; font-size: 12px; white-space: nowrap; }
</style>
