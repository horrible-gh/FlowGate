<template>
  <!-- delete all / reject all for the evidence delete requests of one chat block. The same rules as the upload
       request bar (AttachmentRequestBulkBar.vue), with the confirm on deleting instead of rejecting: shown from two waiting
       requests up, ticked rows narrow it, files used by the test report are left out of deleting. The delete confirm acts on
       the requests it named when it opened; while it is open or a call runs the rows are locked (`update:locked`). -->
  <div v-if="visible" class="edr-bulk" data-test="edr-bulk">
    <div v-if="showControls" class="edr-bulk-bar">
      <label class="edr-bulk-all">
        <input
          type="checkbox"
          data-test="edr-bulk-all"
          :checked="allSelected"
          :indeterminate.prop="someSelected && !allSelected"
          :disabled="locked"
          @change="onToggleAll"
        />
        {{ t('gui.evidence_delete.bulk.select_all') }}
      </label>
      <span v-if="excluded" class="edr-bulk-note" data-test="edr-bulk-excluded">{{ t('gui.evidence_delete.bulk.excluded', { n: excluded }) }}</span>
      <span class="edr-bulk-spacer" />
      <template v-if="!confirming">
        <Button
          size="sm"
          variant="secondary"
          data-test="edr-bulk-reject"
          :loading="busy && running === 'reject'"
          :disabled="busy || !rejectTargets.length"
          @click="run('reject', rejectTargets)"
        >
          {{ t(`gui.evidence_delete.bulk.${selectedPending.length ? 'reject_selected' : 'reject_all'}`, { n: rejectTargets.length }) }}
        </Button>
        <Button size="sm" variant="danger" data-test="edr-bulk-delete" :disabled="busy || !deleteTargets.length" @click="startDelete">
          {{ t(`gui.evidence_delete.bulk.${selectedPending.length ? 'delete_selected' : 'delete_all'}`, { n: deleteTargets.length }) }}
        </Button>
      </template>
    </div>
    <div v-if="confirming" class="edr-bulk-confirm" data-test="edr-bulk-confirm" role="alertdialog">
      <span>{{ t('gui.evidence_delete.bulk.delete_confirm', { n: confirmTargets.length }) }}</span>
      <span class="edr-bulk-spacer" />
      <Button size="sm" variant="secondary" data-test="edr-bulk-delete-no" :disabled="busy" @click="cancelDelete">
        {{ t('gui.evidence_delete.actions.cancel') }}
      </Button>
      <Button size="sm" variant="danger" data-test="edr-bulk-delete-yes" :loading="busy" @click="run('delete', confirmTargets)">
        {{ t('gui.evidence_delete.actions.delete') }}
      </Button>
    </div>
    <p v-if="resultText" class="edr-bulk-result" :class="{ 'is-error': resultError }" role="status" data-test="edr-bulk-result">{{ resultText }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import { evidenceDeleteRequestDecideMany, type EvidenceDeleteBulkSummary, type EvidenceDeleteDecision, type EvidenceDeleteRequest } from './api'

type Row = Pick<EvidenceDeleteRequest, 'id' | 'status' | 'inReport'>

const props = defineProps<{
  /** Every request of the block (decided ones are ignored). */
  requests: readonly Row[]
  /** The ticked request ids (v-model:selected). */
  selected: readonly string[]
}>()

const emit = defineEmits<{
  'update:selected': [ids: string[]]
  /** After a bulk call (also a failed one): the block should be read again. */
  decided: [summary: EvidenceDeleteBulkSummary | null]
  /** The rows' own decisions and tick boxes should be locked (the delete confirm is open or a bulk call runs). */
  'update:locked': [locked: boolean]
  'update:visible': [visible: boolean]
}>()

const { t } = useI18n()

const pending = computed(() => props.requests.filter((r) => r.status === 'pending'))
const selectedPending = computed(() => pending.value.filter((r) => props.selected.includes(r.id)))
const scope = computed(() => (selectedPending.value.length ? selectedPending.value : pending.value))
const deleteTargets = computed(() => scope.value.filter((r) => !r.inReport))
const rejectTargets = computed(() => scope.value)
const excluded = computed(() => scope.value.length - deleteTargets.value.length)
const allSelected = computed(() => pending.value.length > 0 && selectedPending.value.length === pending.value.length)
const someSelected = computed(() => selectedPending.value.length > 0)
const showControls = computed(() => pending.value.length >= 2)

const busy = ref(false)
const running = ref<EvidenceDeleteDecision | null>(null)
const confirming = ref(false)
/** The requests the open delete confirm named; the confirm and the call use these, not the live ticks. */
const confirmTargets = ref<Row[]>([])
const resultText = ref('')
const resultError = ref(false)
const visible = computed(() => showControls.value || confirming.value || !!resultText.value)
const locked = computed(() => busy.value || confirming.value)

watch(visible, (now) => emit('update:visible', now), { immediate: true, flush: 'sync' })
watch(locked, (now) => emit('update:locked', now), { immediate: true, flush: 'sync' })

watch(showControls, (shown) => {
  if (!shown && !busy.value) cancelDelete()
})

function startDelete(): void {
  if (busy.value || !deleteTargets.value.length) return
  confirmTargets.value = deleteTargets.value.slice()
  confirming.value = true
}

function cancelDelete(): void {
  confirming.value = false
  confirmTargets.value = []
}

function onToggleAll(event: Event): void {
  const on = (event.target as HTMLInputElement).checked
  emit('update:selected', on ? pending.value.map((r) => r.id) : [])
}

function summaryText(summary: EvidenceDeleteBulkSummary): string {
  // A delete always reads "n deleted · m skipped", zeros included; a reject reads "n rejected" (skips only when there are some).
  const deleting = summary.decision === 'delete'
  const parts: string[] = [t(`gui.evidence_delete.bulk.${deleting ? 'result_deleted' : 'result_rejected'}`, { n: summary.done })]
  if (deleting || summary.skipped) parts.push(t('gui.evidence_delete.bulk.result_skipped', { n: summary.skipped }))
  if (summary.failed) parts.push(t('gui.evidence_delete.bulk.result_failed', { n: summary.failed }))
  return parts.join(' · ')
}

async function run(decision: EvidenceDeleteDecision, rows: readonly Row[]): Promise<void> {
  if (busy.value) return
  const targets = rows.slice()
  if (!targets.length) return
  busy.value = true
  running.value = decision
  resultText.value = ''
  resultError.value = false
  try {
    const summary = await evidenceDeleteRequestDecideMany(decision, targets.map((r) => r.id))
    resultText.value = summaryText(summary)
    resultError.value = summary.failed > 0
    emit('update:selected', [])
    emit('decided', summary)
  } catch {
    // The call may have been processed in part: never claim either way, read the block again.
    resultText.value = t('gui.evidence_delete.bulk.unconfirmed')
    resultError.value = true
    emit('decided', null)
  } finally {
    busy.value = false
    running.value = null
    cancelDelete()
  }
}
</script>

<style scoped>
.edr-bulk {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.edr-bulk-bar,
.edr-bulk-confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}
.edr-bulk-confirm {
  padding: 6px 8px;
  border: 1px solid var(--fg2-status-danger-border);
  background: var(--fg2-status-danger-bg);
  border-radius: var(--fg2-control-radius-sm);
}
.edr-bulk-all {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}
.edr-bulk-spacer {
  flex: 1 1 auto;
}
.edr-bulk-note {
  color: var(--fg2-status-warning-fg);
}
.edr-bulk-result {
  margin: 0;
  font-size: 12px;
  color: var(--fg2-muted);
}
.edr-bulk-result.is-error {
  color: var(--fg2-status-warning-fg, var(--fg2-muted));
}
</style>
