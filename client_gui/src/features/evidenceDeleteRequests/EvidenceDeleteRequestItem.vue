<template>
  <!-- one chat AI request to delete a test evidence file. The same shape and lock rules as the upload request row
       (AttachmentRequestItem.vue); deleting cannot be undone, so 「삭제」 asks once in the row and 「거절」 does not.
       `disabled` (the block's bulk call or delete confirm) locks the decisions and the tick box, not preview / download. -->
  <div
    class="edr-item"
    :class="{ 'is-done': !pending }"
    :data-status="current.status"
    :data-in-report="blocked || undefined"
    data-test="edr-item"
    :data-request="current.id"
  >
    <div class="edr-head">
      <input
        v-if="selectable && pending"
        type="checkbox"
        class="edr-check"
        data-test="edr-select"
        :checked="selected"
        :disabled="disabled"
        :aria-label="t('gui.evidence_delete.bulk.select_one', { name: current.filename })"
        @change="onSelect"
      />
      <span class="edr-name" :class="{ 'is-gone': deleted }" :title="current.filename" data-test="edr-name">{{ current.filename }}</span>
      <span class="edr-state" :data-tone="tone" data-test="edr-state">
        {{ blocked ? t('gui.evidence_delete.in_report') : t(`gui.evidence_delete.status.${statusKey}`) }}
      </span>
    </div>
    <div class="edr-foot">
      <span class="edr-meta">
        <span>{{ sizeText }}</span>
        <span v-if="cardText" data-test="edr-card">{{ t('gui.evidence_delete.card', { name: cardText }) }}</span>
        <span v-if="current.caseId" data-test="edr-case">
          {{ current.attempt != null
            ? t('gui.evidence_delete.case_attempt', { id: current.caseId, n: current.attempt })
            : t('gui.evidence_delete.case', { id: current.caseId }) }}
        </span>
        <span v-if="pending && current.providerName">{{ t('gui.evidence_delete.by_ai', { name: current.providerName }) }}</span>
      </span>
      <div v-if="!fileGone || (pending && !confirming)" class="edr-actions">
        <template v-if="!fileGone">
          <Button size="sm" variant="ghost" data-test="edr-preview" :aria-expanded="previewOpen" @click="togglePreview">
            {{ previewOpen ? t('gui.evidence_delete.actions.hide_preview') : t('gui.evidence_delete.actions.preview') }}
          </Button>
          <Button size="sm" variant="ghost" data-test="edr-download" :disabled="downloading" @click="download">
            {{ t('gui.evidence_delete.actions.download') }}
          </Button>
        </template>
        <template v-if="pending && !confirming">
          <Button size="sm" variant="secondary" data-test="edr-reject" :disabled="busy || disabled" @click="decide('reject')">
            {{ t('gui.evidence_delete.actions.reject') }}
          </Button>
          <Button
            size="sm"
            variant="danger"
            data-test="edr-delete"
            :disabled="busy || disabled || blocked"
            :title="blocked ? t('gui.evidence_delete.in_report_hint') : undefined"
            @click="confirming = true"
          >
            {{ t('gui.evidence_delete.actions.delete') }}
          </Button>
        </template>
      </div>
    </div>
    <p v-if="current.note" class="edr-note" data-test="edr-note">{{ t('gui.evidence_delete.note', { note: current.note }) }}</p>
    <p v-if="blocked" class="edr-warn" data-test="edr-in-report">{{ t('gui.evidence_delete.in_report_warn') }}</p>
    <p v-if="skipText" class="edr-result" data-test="edr-result">{{ skipText }}</p>

    <div v-if="confirming && pending" class="edr-confirm" data-test="edr-confirm" role="alertdialog">
      <span>{{ t('gui.evidence_delete.confirm_one') }}</span>
      <span class="edr-spacer" />
      <Button size="sm" variant="secondary" data-test="edr-confirm-no" :disabled="busy" @click="confirming = false">
        {{ t('gui.evidence_delete.actions.cancel') }}
      </Button>
      <Button size="sm" variant="danger" data-test="edr-confirm-yes" :loading="busy" :disabled="disabled || blocked" @click="decide('delete')">
        {{ t('gui.evidence_delete.actions.delete') }}
      </Button>
    </div>

    <p v-if="errorText" class="edr-error" role="alert" data-test="edr-error">{{ errorText }}</p>

    <div v-if="previewOpen && !fileGone" class="edr-preview" data-test="edr-preview-body">
      <p v-if="previewState === 'loading'" class="edr-muted">{{ t('gui.evidence_delete.preview.loading') }}</p>
      <p v-else-if="previewState === 'failed'" class="edr-error">{{ t('gui.evidence_delete.preview.failed') }}</p>
      <template v-else-if="preview">
        <img v-if="preview.kind === 'image'" :src="preview.src" :alt="current.filename" class="edr-image" data-test="edr-preview-image" />
        <!-- Text only, never rendered as HTML. -->
        <pre v-else-if="preview.kind === 'text'" class="edr-text" data-test="edr-preview-text">{{ preview.text }}</pre>
        <p v-else class="edr-muted" data-test="edr-preview-binary">{{ t('gui.evidence_delete.preview.binary') }}</p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import {
  EVIDENCE_DELETE_STATUSES,
  evidenceDeleteErrorOf,
  evidenceDeleteRequestContent,
  evidenceDeleteRequestDecide,
  evidenceDeleteRequestPreview,
  type EvidenceDeleteDecision,
  type EvidenceDeletePreview,
  type EvidenceDeleteRequest,
} from './api'

const props = defineProps<{
  request: EvidenceDeleteRequest
  /** A tick box for the block's bulk delete / reject (shown while the request waits). */
  selectable?: boolean
  selected?: boolean
  /** The block's bulk call or delete confirm is on: no decision and no tick from this row meanwhile. */
  disabled?: boolean
}>()

const emit = defineEmits<{ decided: [request: EvidenceDeleteRequest]; select: [id: string, selected: boolean] }>()

const { t } = useI18n()

const local = ref<EvidenceDeleteRequest | null>(null)
watch(
  () => props.request,
  () => {
    // A newer server read replaces what this row decided locally.
    local.value = null
  },
)
const current = computed<EvidenceDeleteRequest>(() => local.value ?? props.request)
const pending = computed(() => current.value.status === 'pending')
const deleted = computed(() => current.value.status === 'deleted')
const fileGone = computed(() => deleted.value || (current.value.status === 'skipped' && current.value.resultCode === 'evidence_not_found'))
/** Used by the test report: it cannot be deleted, only rejected. */
const blocked = computed(() => pending.value && current.value.inReport)
const statusKey = computed(() => ((EVIDENCE_DELETE_STATUSES as readonly string[]).includes(current.value.status) ? current.value.status : 'failed'))
const tone = computed(() => {
  if (blocked.value) return 'warning'
  const status = statusKey.value
  return status === 'pending' ? 'danger' : status === 'failed' ? 'failed' : status === 'deleted' ? 'success' : status === 'skipped' ? 'warning' : 'neutral'
})
const cardText = computed(() => current.value.cardName ?? current.value.tsDocId)
const sizeText = computed(() => {
  const n = current.value.size
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
})
const SKIP_CODES = ['evidence_in_report', 'evidence_not_found']
const skipText = computed(() => {
  const code = current.value.resultCode
  return current.value.status === 'skipped' && code && SKIP_CODES.includes(code) ? t(`gui.evidence_delete.skipped.${code}`) : ''
})

const busy = ref(false)
const confirming = ref(false)
const errorText = ref('')

function onSelect(event: Event): void {
  emit('select', current.value.id, (event.target as HTMLInputElement).checked)
}

async function decide(decision: EvidenceDeleteDecision): Promise<void> {
  if (busy.value || props.disabled || (decision === 'delete' && blocked.value)) return
  busy.value = true
  errorText.value = ''
  try {
    const updated = await evidenceDeleteRequestDecide(current.value.id, decision)
    local.value = updated
    confirming.value = false
    emit('decided', updated)
  } catch (error) {
    errorText.value = t(`gui.evidence_delete.errors.${evidenceDeleteErrorOf(error)}`)
  } finally {
    busy.value = false
  }
}

const previewOpen = ref(false)
const previewState = ref<'idle' | 'loading' | 'ready' | 'failed'>('idle')
const preview = ref<EvidenceDeletePreview | null>(null)

async function togglePreview(): Promise<void> {
  previewOpen.value = !previewOpen.value
  if (!previewOpen.value || previewState.value === 'ready' || previewState.value === 'loading') return
  previewState.value = 'loading'
  try {
    preview.value = await evidenceDeleteRequestPreview(current.value.id)
    previewState.value = 'ready'
  } catch {
    previewState.value = 'failed'
  }
}

const downloading = ref(false)

async function download(): Promise<void> {
  if (downloading.value) return
  downloading.value = true
  errorText.value = ''
  try {
    const blob = await evidenceDeleteRequestContent(current.value.id)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = current.value.filename
    anchor.rel = 'noopener'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (error) {
    errorText.value = t(`gui.evidence_delete.errors.${evidenceDeleteErrorOf(error)}`)
  } finally {
    downloading.value = false
  }
}
</script>

<style scoped>
.edr-item {
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-text);
}
.edr-item[data-status='pending'] {
  border-color: var(--fg2-status-danger-border);
}
.edr-item.is-done {
  opacity: 0.8;
}
.edr-head {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}
.edr-check {
  flex: none;
  margin: 0;
}
.edr-name {
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
  flex: 1 1 auto;
}
.edr-name.is-gone {
  text-decoration: line-through;
  color: var(--fg2-muted);
}
.edr-state {
  flex: none;
  font-size: 11.5px;
  padding: 1px 8px;
  border-radius: var(--fg2-control-radius-pill);
  border: 1px solid var(--fg2-line-strong);
  color: var(--fg2-control-fg);
}
.edr-state[data-tone='danger'] {
  border-color: var(--fg2-status-danger-border);
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
}
.edr-state[data-tone='warning'] {
  border-color: var(--fg2-status-warning-border);
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
}
.edr-state[data-tone='success'] {
  border-color: var(--fg2-status-success-border);
  background: var(--fg2-status-success-bg);
  color: var(--fg2-status-success-fg);
}
.edr-state[data-tone='failed'] {
  color: var(--fg2-status-danger-fg);
}
.edr-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}
.edr-meta {
  display: flex;
  gap: 4px 10px;
  flex: 1 1 140px;
  min-width: 0;
  flex-wrap: wrap;
  color: var(--fg2-muted);
  font-size: 12px;
}
.edr-meta > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}
.edr-actions {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
  flex-wrap: wrap;
  margin-left: auto;
}
.edr-note,
.edr-result,
.edr-warn {
  margin: 0;
  font-size: 12px;
  color: var(--fg2-control-fg);
}
.edr-warn {
  color: var(--fg2-status-warning-fg);
}
.edr-muted {
  color: var(--fg2-muted);
  font-size: 12px;
}
.edr-error {
  margin: 0;
  font-size: 12px;
  color: var(--fg2-status-danger-fg);
}
.edr-confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 6px 8px;
  border: 1px solid var(--fg2-status-danger-border);
  background: var(--fg2-status-danger-bg);
  border-radius: var(--fg2-control-radius-sm);
}
.edr-spacer {
  flex: 1 1 auto;
}
.edr-preview {
  max-height: 320px;
  overflow: auto;
  border-top: 1px dashed var(--fg2-line-strong);
  padding-top: 6px;
}
.edr-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  color: var(--fg2-control-fg);
}
.edr-image {
  max-width: 100%;
  max-height: 300px;
}
</style>
