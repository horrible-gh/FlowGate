<template>
  <!-- 「기존 카드에 적용」: the dry-run preview is the confirmation; [적용] sends its `expected` with a new `request_id`. -->
  <div class="cr-apply" data-test="card-run-apply">
    <div class="fgs-sec-head"><h3>{{ t('gui.settings.card_run.apply.title') }}</h3></div>
    <ul v-if="changedFields.length" class="cr-apply-fields">
      <li v-for="field in changedFields" :key="field" :data-field="field" data-change="true">{{ label(field) }} → <b>{{ formatted(effective[field], field) }}</b></li>
    </ul>
    <div class="cr-apply-scope">
      <label>{{ t('gui.settings.card_run.apply.scope') }}
        <select v-model="scope" class="cr-apply-select" :disabled="loading || sending || !!sent" data-test="card-run-apply-scope">
          <option value="all">{{ t('gui.settings.card_run.apply.scope_all') }}</option>
          <option value="flow" :disabled="!flowId">{{ t('gui.settings.card_run.apply.scope_flow') }}</option>
        </select>
      </label>
      <span v-if="result" class="cr-muted" data-test="card-run-apply-counts">{{ t('gui.settings.card_run.apply.counts', { flows: result.flows.length, cards: cardCount }) }}</span>
    </div>
    <LoadingState v-if="loading" :label="t('gui.common.loading')" />
    <p v-else-if="loadError" class="fgs-error" role="alert">{{ loadError }} <Button variant="ghost" size="sm" @click="preview">{{ t('gui.common.retry') }}</Button></p>
    <template v-else-if="result">
      <p v-if="!cardCount && !failed" class="cr-muted" data-test="card-run-apply-empty">{{ t('gui.settings.card_run.apply.empty') }}</p>
      <template v-else>
        <div class="fgs-table-wrap cr-apply-table">
          <table class="fgs-t">
            <thead><tr><th>{{ t('gui.settings.card_run.apply.card') }}</th><th v-for="field in columns" :key="field">{{ label(field) }}</th></tr></thead>
            <tbody v-for="flow in result.flows" :key="flow.flow_id" :data-flow="flow.flow_id">
              <tr class="cr-flow"><td :colspan="columns.length + 1"><b>{{ flow.flow_name }}</b><span v-if="flowError(flow)" class="fgs-error" role="alert" data-test="card-run-apply-flow-error"> · {{ t('gui.settings.card_run.apply.flow_failed', { error: flowError(flow) }) }}</span></td></tr>
              <tr v-for="card in flow.cards" :key="card.node_key" :data-card="card.node_key">
                <td :data-done="card.done ? 'true' : undefined">{{ card.done ? t('gui.settings.card_run.apply.done', { name: card.card_name }) : card.card_name }}</td>
                <td v-for="field in columns" :key="field" :class="`is-${valueOf(card, field)?.status ?? 'none'}`" :data-status="valueOf(card, field)?.status ?? 'none'">{{ cellText(card, field) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="cr-apply-summary" data-test="card-run-apply-summary">{{ summaryText }}</p>
      </template>
    </template>
    <p v-if="sendError" class="fgs-error" role="alert">{{ sendError }}</p>
    <div class="cr-apply-actions">
      <Button variant="secondary" :disabled="sending" data-test="card-run-apply-cancel" @click="emit('close')">{{ t(finished ? 'gui.common.close' : 'gui.common.cancel') }}</Button>
      <Button v-if="!finished" variant="primary" :loading="sending" :disabled="!canApply" data-test="card-run-apply-submit" @click="apply">{{ t('gui.settings.card_run.apply.apply') }}</Button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { durationParts } from '@/features/designer/inspector/parts/durationModel'
import { isCardRunCountField, type CardRunDefaultsKey } from '@shared/myCardRunDefaults'
import { applyCardRunDefaults, type CardRunApplyCard, type CardRunApplyFlow, type CardRunApplyRequest, type CardRunApplyResult, type CardRunSkipReason } from '../meApi'

// fields: the tab's own defaults (「실행 시간」 the four times, 「횟수」 the three counts); only they are read and applied.
const props = defineProps<{ effective: Record<CardRunDefaultsKey, number>; fields: readonly CardRunDefaultsKey[]; flowId: string | null }>()
const emit = defineEmits<{ close: []; applied: [cards: number] }>()
const { t } = useI18n()

const SKIP_REASONS: readonly CardRunSkipReason[] = ['card_explicit', 'running', 'time_machine', 'no_permission', 'changed_since_preview']

const scope = ref<'all' | 'flow'>('all')
const result = ref<CardRunApplyResult | null>(null)
const loading = ref(false)
const loadError = ref('')
const sending = ref(false)
const sendError = ref('')
/** Applied, and some Flow failed: the answer stays on screen with [닫기] only. */
const finished = ref(false)
/** The Flow the shown preview was read for (null = all), and the id its [적용] sends. */
let previewFlowId: string | null = null
let requestId = ''
/** The [적용] body once sent: a resend goes out unchanged, and the scope holds until it is answered. */
const sent = shallowRef<CardRunApplyRequest | null>(null)
let seq = 0
let disposed = false

const errorText = (err: unknown, key: string) => (err instanceof Error && err.message ? err.message : t(key))
const newRequestId = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `card-run-${Date.now()}-${Math.random().toString(36).slice(2)}`)

/** Missing lists and counts read as empty, so an answer short of a part still draws. */
function normalized(raw: CardRunApplyResult): CardRunApplyResult {
  const flows = (Array.isArray(raw?.flows) ? raw.flows : []).map((flow) => ({
    ...flow,
    cards: (Array.isArray(flow.cards) ? flow.cards : []).map((card) => ({ ...card, fields: Array.isArray(card.fields) ? card.fields : [] })),
  }))
  const summary = raw?.summary
  return {
    dry_run: raw?.dry_run !== false,
    flows,
    summary: { cards_changed: summary?.cards_changed ?? 0, values_changed: summary?.values_changed ?? 0, done_cards: summary?.done_cards ?? 0, skipped: summary?.skipped ?? {} },
    own_case_timeouts: raw?.own_case_timeouts ?? 0,
  }
}

async function preview(): Promise<void> {
  if (sent.value) return
  const mine = ++seq
  const flowId = scope.value === 'flow' ? props.flowId : null
  loading.value = true
  loadError.value = ''
  sendError.value = ''
  try {
    const data = normalized(await applyCardRunDefaults({ dry_run: true, flow_id: flowId, fields: [...props.fields] }))
    if (disposed || mine !== seq) return
    result.value = data
    previewFlowId = flowId
    requestId = newRequestId()
  } catch (err) {
    if (disposed || mine !== seq) return
    result.value = null
    loadError.value = errorText(err, 'gui.settings.self.errors.load_failed')
  } finally {
    if (!disposed && mine === seq) loading.value = false
  }
}

async function apply(): Promise<void> {
  const shown = result.value
  if (!shown || !canApply.value) return
  const body = sent.value ?? (sent.value = {
    dry_run: false,
    flow_id: previewFlowId,
    fields: [...props.fields],
    expected: shown.flows.flatMap((flow) => flow.cards.map((card) => ({ flow_id: flow.flow_id, node_key: card.node_key, settings_version: card.settings_version }))),
    request_id: requestId,
  })
  sending.value = true
  sendError.value = ''
  try {
    const data = normalized(await applyCardRunDefaults(body))
    if (disposed) return
    sent.value = null
    emit('applied', data.summary.cards_changed)
    if (data.flows.some((flow) => flowError(flow))) {
      result.value = data
      finished.value = true
    } else {
      emit('close')
    }
  } catch (err) {
    if (!disposed) sendError.value = errorText(err, 'gui.settings.self.errors.save_failed')
  } finally {
    if (!disposed) sending.value = false
  }
}

const label = (field: CardRunDefaultsKey) => t(`gui.settings.card_run.${field}`)
/** A time as `1 hour 30 min`; a count as `3 times`, `restart` -1 as 「끝날 때까지」. */
function formatted(value: number | null, field: CardRunDefaultsKey): string {
  if (value == null) return '—'
  if (isCardRunCountField(field)) return t(field === 'restart' && value === -1 ? 'gui.settings.card_run.count.until_done' : value === 0 ? 'gui.settings.card_run.count.none' : 'gui.settings.card_run.count.times', { n: value })
  return durationParts(value).map(([n, part]) => t(`gui.designer.inspector.run_settings.duration.part_${part}`, { n })).join(' ')
}

const allValues = computed(() => result.value?.flows.flatMap((flow) => flow.cards.flatMap((card) => card.fields)) ?? [])
/** My defaults some card takes: only they are listed. */
const changing = computed(() => new Set(allValues.value.filter((value) => value.status === 'change').map((value) => value.default_field)))
const changedFields = computed(() => props.fields.filter((field) => changing.value.has(field)))
/** One column per default any listed card has. */
const columns = computed(() => props.fields.filter((field) => allValues.value.some((value) => value.default_field === field)))
const cardCount = computed(() => result.value?.flows.reduce((sum, flow) => sum + flow.cards.length, 0) ?? 0)
/** Some Flow failed to apply: the table stays so its row shows the error, even with no card. */
const failed = computed(() => result.value?.flows.some((flow) => !!flowError(flow)) ?? false)
const canApply = computed(() => !!result.value && !loading.value && !sending.value && !finished.value && result.value.summary.values_changed > 0)

const valueOf = (card: CardRunApplyCard, field: CardRunDefaultsKey) => card.fields.find((value) => value.default_field === field)

function cellText(card: CardRunApplyCard, field: CardRunDefaultsKey): string {
  const value = valueOf(card, field)
  if (!value) return '—'
  if (value.status === 'change') return t('gui.settings.card_run.apply.change', { from: formatted(value.current, field), to: formatted(value.new, field) })
  if (value.status === 'same_value') return t('gui.settings.card_run.apply.same_value', { value: formatted(value.current, field) })
  const reason = value.skip_reason
  if (reason === 'card_explicit') return t('gui.settings.card_run.apply.skip.card_explicit', { value: formatted(value.current, field) })
  // `running` covers a run and a test run; only a test card can be in a test run.
  if (reason === 'running' && card.card_kind === 'test') return t('gui.settings.card_run.apply.skip.running_test')
  return t(`gui.settings.card_run.apply.skip.${reason && SKIP_REASONS.includes(reason) ? reason : 'other'}`)
}

function flowError(flow: CardRunApplyFlow): string {
  const error = flow.error
  if (error == null || error === false || error === '') return ''
  if (typeof error === 'string') return error
  const body = error as { message?: unknown; code?: unknown }
  return typeof body.message === 'string' ? body.message : typeof body.code === 'string' ? body.code : t('gui.settings.self.errors.save_failed')
}

const summaryText = computed(() => {
  const data = result.value
  if (!data) return ''
  const { cards_changed: cards, values_changed: values, done_cards: done, skipped } = data.summary
  const parts = [values ? t(done ? 'gui.settings.card_run.apply.summary.changed_done' : 'gui.settings.card_run.apply.summary.changed', { cards, values, done }) : t('gui.settings.card_run.apply.summary.none')]
  const skips = SKIP_REASONS.filter((reason) => (skipped[reason] ?? 0) > 0).map((reason) => t(`gui.settings.card_run.apply.summary.skip_${reason}`, { n: skipped[reason] }))
  if (skips.length) parts.push(t('gui.settings.card_run.apply.summary.skipped', { list: skips.join(', ') }))
  if (data.own_case_timeouts > 0 && props.fields.includes('code_case_timeout_sec')) parts.push(t('gui.settings.card_run.apply.summary.own_cases', { n: data.own_case_timeouts }))
  return parts.join(' ')
})

watch(scope, () => { void preview() })
// The open Flow changed (or closed) under 「지금 열린 Flow만」: read again, or fall back to all.
watch(() => props.flowId, (id) => {
  if (scope.value !== 'flow' || finished.value || sent.value) return
  if (!id) scope.value = 'all'
  else void preview()
})
onMounted(() => { void preview() })
onBeforeUnmount(() => { disposed = true })
</script>

<style scoped>
.cr-apply { display: flex; flex-direction: column; gap: 10px; font-size: 13px; color: var(--fg2-theme-text, #d5e3f2); }
.cr-apply .fgs-sec-head { margin: 0; }
.cr-apply-fields { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 3px; }
.cr-muted { color: var(--fg2-theme-muted, #94a8c0); }
.cr-apply-scope { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.cr-apply-scope label { display: inline-flex; align-items: center; gap: 8px; }
.cr-apply-select { font: inherit; font-size: 12px; color: var(--fg2-theme-text, #dbe6f3); background: var(--fg2-field, #0d2035); border: 1px solid var(--fg2-field-line, #2a3a52); border-radius: var(--fg2-theme-r, 6px); padding: 4px 8px; }
.cr-apply-table .fgs-t td, .cr-apply-table .fgs-t th { padding: 7px 12px; }
.cr-flow td { background: var(--fg2-side, #0a1b2e); color: var(--fg2-theme-text, #ebf3fe); }
.cr-apply-table td.is-change { color: var(--fg2-theme-text, #ebf3fe); }
.cr-apply-table td.is-same_value, .cr-apply-table td.is-skipped, .cr-apply-table td.is-none { color: var(--fg2-theme-muted, #94a8c0); }
.cr-apply-summary { margin: 0; color: var(--fg2-theme-text-2, #c9d7e8); font-size: 12px; }
.cr-apply-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
