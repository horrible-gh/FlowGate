<template>
  <!-- the chat AI's test evidence delete requests of one run, as one block below that run's AI message (the server's
       anchor), the same way as the upload request block (TimelineAttachments.vue). Each row and the bulk bar are the
       container's components. -->
  <section class="tl-edr" data-test="tl-evidence-deletes" :data-run="activity.runId ?? ''">
    <div class="tl-edr-head">
      <LineIcon name="trash" class="tl-edr-icon" />
      <span>{{ t('gui.evidence_delete.title') }}</span>
      <span v-if="pendingCount" class="tl-edr-pending" data-test="tl-evidence-deletes-pending">
        {{ t('gui.evidence_delete.pending_n', { n: pendingCount }) }}
      </span>
    </div>
    <component
      :is="bulk"
      v-if="row && bulk"
      v-model:selected="selected"
      :requests="bulkRows"
      @decided="onBulkDecided"
      @update:locked="bulkLocked = $event"
    />
    <div class="tl-edr-list">
      <template v-if="row">
        <component
          :is="row"
          v-for="request in shown"
          :key="request.id"
          :request="request"
          :selectable="!!bulk && waitingCount >= 2"
          :selected="selected.includes(request.id)"
          :disabled="bulkLocked"
          @decided="onDecided"
          @select="onSelect"
        />
      </template>
      <!-- Without the container's row: the requests are still listed (name and state), never hidden. -->
      <template v-else>
        <p v-for="request in activity.requests" :key="request.id" class="tl-edr-line" data-test="tl-evidence-deletes-line">
          {{ request.filename }} · {{ t(`gui.evidence_delete.status.${statusKey(request.status)}`) }}
        </p>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, ref, watch, type Component, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import LineIcon from '../../components/ui/LineIcon.vue'
import {
  EVIDENCE_DELETE_REQUEST_BULK,
  EVIDENCE_DELETE_REQUEST_REFRESH,
  EVIDENCE_DELETE_REQUEST_ROW,
  type ConversationEvidenceDeleteRequest,
  type EvidenceDeleteRequestActivity,
} from './types'

const props = defineProps<{ activity: EvidenceDeleteRequestActivity }>()

const { t } = useI18n()

const injected = inject<Ref<Component | null> | null>(EVIDENCE_DELETE_REQUEST_ROW, null)
const row = computed(() => injected?.value ?? null)
const injectedBulk = inject<Ref<Component | null> | null>(EVIDENCE_DELETE_REQUEST_BULK, null)
const bulk = computed(() => injectedBulk?.value ?? null)
const refresh = inject<(() => unknown) | null>(EVIDENCE_DELETE_REQUEST_REFRESH, null)
const bulkLocked = ref(false)

// Rows a bulk decision answered, until the next server read of the activity replaces them.
const answered = ref<Record<string, ConversationEvidenceDeleteRequest>>({})
const shown = computed(() => props.activity.requests.map((r) => answered.value[r.id] ?? r))
const selected = ref<string[]>([])

const STATUSES = ['pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed']
const statusKey = (status: string) => (STATUSES.includes(status) ? status : 'failed')

// Decisions made from this block's rows, until the next server read of the activity replaces them.
const decided = ref<Record<string, string>>({})
watch(
  () => props.activity,
  () => {
    decided.value = {}
    answered.value = {}
    const open = new Set(props.activity.requests.filter((r) => r.status === 'pending').map((r) => r.id))
    selected.value = selected.value.filter((id) => open.has(id))
  },
)

const pendingCount = computed(
  () =>
    shown.value.filter((r) => {
      const status = decided.value[r.id] ?? r.status
      return status === 'pending' || status === 'deleting'
    }).length,
)

const bulkRows = computed(() => shown.value.map((r) => (decided.value[r.id] ? { ...r, status: decided.value[r.id] } : r)))

// Only waiting rows count for ticking, the same count the bulk bar shows itself from (two or more); rows being
// processed are left out. Ticks are dropped once fewer than two wait, as the bar that would act on them is gone.
const waitingCount = computed(() => bulkRows.value.filter((r) => r.status === 'pending').length)
watch(waitingCount, (n) => {
  if (n < 2 && selected.value.length) selected.value = []
})

function onDecided(request: { id: string; status: string }): void {
  decided.value = { ...decided.value, [request.id]: request.status }
  selected.value = selected.value.filter((id) => id !== request.id)
}

function onSelect(id: string, on: boolean): void {
  const rest = selected.value.filter((value) => value !== id)
  selected.value = on ? [...rest, id] : rest
}

function onBulkDecided(summary: { results?: readonly { id: string; request: ConversationEvidenceDeleteRequest | null }[] } | null): void {
  const next = { ...answered.value }
  for (const result of summary?.results ?? []) if (result.request) next[result.id] = result.request
  answered.value = next
  void refresh?.()
}
</script>

<style scoped>
.tl-edr {
  margin: 4px 0 8px 32px;
  padding: 8px;
  border-radius: 8px;
  border: 1px solid var(--fg2-status-danger-border, #cf222e);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tl-edr-head {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
}
.tl-edr-icon {
  width: 14px;
  height: 14px;
}
.tl-edr-pending {
  margin-left: auto;
  font-size: 12px;
  font-weight: 400;
  color: var(--fg2-status-danger-fg, #cf222e);
}
.tl-edr-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tl-edr-line {
  margin: 0;
  font-size: 12px;
}
</style>
