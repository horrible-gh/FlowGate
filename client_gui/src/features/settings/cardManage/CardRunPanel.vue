<template>
  <!-- One row per time ([number][unit ▾], seconds); my own value carries a yellow dot and [↺] (PATCH null, the system value in its title). Saved at once. -->
  <div class="card-run-panel" :class="{ 'is-window': inWindow }" data-test="card-run-panel">
    <LoadingState v-if="state === 'loading'" :label="t('gui.common.loading')" />
    <ErrorState v-else-if="state === 'error' || !prefs" :title="t('gui.settings.errors.load_failed')">
      <template #action><Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button></template>
    </ErrorState>
    <CardRunApplyPreview v-else-if="applying" :effective="prefs.effective" :fields="CARD_RUN_DEFAULTS_FIELDS" :flow-id="flowId ?? null" @close="applying = false" @applied="onApplied" />
    <template v-else>
      <div v-for="group in GROUPS" :key="group.id" class="fgs-sec" :data-card="group.id">
        <div v-if="!inWindow" class="fgs-sec-head"><h3>{{ t(`gui.settings.card_run.${group.id}`) }}</h3></div>
        <div class="fgs-rows">
          <div v-for="field in group.fields" :key="field" class="fgs-row card-run-row" :class="{ 'is-mine': mine(field) }" :data-field="field" :data-mine="mine(field) ? 'true' : undefined">
            <div class="fgs-row-label">
              <strong>{{ t(`gui.settings.card_run.${field}`) }}<span v-if="mine(field)" class="card-run-dot" :title="t('gui.settings.card_run.changed')" data-testid="card-run-dot" /></strong>
            </div>
            <div class="fgs-row-ctrl">
              <InspectorDurationInput
                :model-value="prefs.effective[field]"
                :min="prefs.ranges[field][0]"
                :max="prefs.ranges[field][1]"
                :disabled="saving"
                :label="t(`gui.settings.card_run.${field}`)"
                :test-id="`card-run-${field}`"
                @update:model-value="(seconds: number) => set(field, seconds)"
              />
              <button
                v-if="mine(field)"
                type="button"
                class="card-run-reset"
                :disabled="saving"
                :title="resetTitle(field)"
                :aria-label="`${t(`gui.settings.card_run.${field}`)} · ${resetTitle(field)}`"
                data-testid="card-run-reset"
                @click="reset(field)"
              >↺</button>
              <!-- a row without my value keeps [↺]'s room empty, so the boxes of every row stand in one column
                   (the row is right-aligned: without it the changed row's boxes moved 34px left). -->
              <span v-else class="card-run-reset-slot" aria-hidden="true" data-testid="card-run-reset-slot" />
            </div>
          </div>
        </div>
      </div>
      <div class="card-run-foot">
        <Button variant="secondary" size="sm" :disabled="saving" data-testid="card-run-apply-open" @click="applying = true">{{ t('gui.settings.card_run.apply_open') }}</Button>
      </div>
    </template>
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import InspectorDurationInput from '@/features/designer/inspector/parts/InspectorDurationInput.vue'
import { durationParts } from '@/features/designer/inspector/parts/durationModel'
import { CARD_RUN_DEFAULTS_FIELDS, useMyCardRunDefaults, type CardRunDefaultsField } from '@shared/myCardRunDefaults'
import '../settings.css'
import { getCardRunDefaults, saveCardRunDefaults } from '../meApi'
import CardRunApplyPreview from './CardRunApplyPreview.vue'

// flowId: the Flow open in the Designer (the window passes it); none on the settings page, so 「지금 열린 Flow만」 is off there.
// inWindow: the 「내 카드 관리」 window shows the four rows as one list (no group titles or boxes).
defineProps<{ flowId?: string | null; inWindow?: boolean }>()

const GROUPS: readonly { id: 'run' | 'test'; fields: readonly CardRunDefaultsField[] }[] = [
  { id: 'run', fields: ['time_limit_sec', 'verify_run_sec'] },
  { id: 'test', fields: ['ai_judge_run_sec', 'code_case_timeout_sec'] },
]

const { t } = useI18n()
const toasts = ref<ToastHostItem[]>([])
function pushToast(message: string, tone: ToastHostItem['tone'] = 'danger'): void {
  toasts.value = [...toasts.value, { id: `card-run-${Date.now()}-${Math.random()}`, message, tone, duration: 3500 }]
}
function dismissToast(id: string | number): void {
  toasts.value = toasts.value.filter((item) => item.id !== id)
}

const { prefs, state, saving, load, set, reset, dispose } = useMyCardRunDefaults({
  fetch: getCardRunDefaults,
  save: saveCardRunDefaults,
  onSaveError: (err) => pushToast(err instanceof Error && err.message ? err.message : t('gui.settings.self.errors.save_failed')),
})

/** 「기존 카드에 적용」 preview is shown in place of the rows. */
const applying = ref(false)
function onApplied(cards: number): void {
  pushToast(t('gui.settings.card_run.apply.applied', { n: cards }), 'success')
}

/** The row has my own value (not the system's). */
const mine = (field: CardRunDefaultsField) => prefs.value?.values[field] != null

/** `5 min`, `4 hours`, `1 hour 30 min` — the duration input's own part words. */
function formatted(seconds: number): string {
  return durationParts(seconds).map(([n, part]) => t(`gui.designer.inspector.run_settings.duration.part_${part}`, { n })).join(' ')
}
/** [↺]: `Back to default · 4 hours`. */
const resetTitle = (field: CardRunDefaultsField) => `${t('gui.settings.card_run.reset')} · ${formatted(prefs.value?.system[field] ?? 0)}`

onMounted(() => { void load() })
onBeforeUnmount(dispose)
</script>

<style scoped>
.card-run-row .fgs-row-label { overflow-wrap: anywhere; }
/* the boxes and [↺] keep their width at any window width (settings.css caps the controls at 60%). */
.card-run-row .fgs-row-ctrl { flex-wrap: nowrap; max-width: none; }
/* the number box takes the unit box's height and font size (the shared input's own 12px is for the Inspector). */
.card-run-row :deep(.inspector-duration-amount) { height: var(--fg2-control-h-md, 36px); font-size: var(--fg2-control-font-size, 13px); }
.card-run-dot { width: 7px; height: 7px; border-radius: 50%; background: #f0a23a; display: inline-block; flex: 0 0 7px; }
/* [↺] and the empty room kept for it on a row without my value take the same width. */
.card-run-reset, .card-run-reset-slot { box-sizing: border-box; flex: 0 0 26px; width: 26px; }
.card-run-reset {
  font: inherit; font-size: 12px; line-height: 1; color: #7fb0ff; background: transparent; cursor: pointer;
  border: 1px solid #2a3a52; border-radius: 5px; padding: 3px 0; text-align: center;
}
.card-run-reset-slot { display: inline-block; }
.card-run-reset:disabled { opacity: 0.5; cursor: default; }
.card-run-foot { display: flex; justify-content: flex-end; margin-top: 14px; }
.is-window .fgs-sec { margin: 0; }
.is-window .fgs-sec + .fgs-sec { border-top: 1px solid #22364d; }
.is-window .fgs-rows { border: 0; border-radius: 0; background: transparent; }
.is-window .fgs-row { min-height: 0; gap: 12px; padding: 6px 2px; border-bottom: 0; }
</style>
