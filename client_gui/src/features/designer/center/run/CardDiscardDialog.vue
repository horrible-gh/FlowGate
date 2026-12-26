<template>
  <!-- a card's discard confirmation (Discard card) — asked once, the reason optional. It says what stays (the card,
       greyed, with its instruction and report) and what moves on (its AI work stops, the cards below it and the Flow no
       longer wait for it), and that Undo discard takes it back. A refusal shows the server's reason; a Undo discard that was
       refused opens it with that reason only. -->
  <ModalShell
    :open="dialog !== null"
    size="sm"
    :close-on-escape="!running"
    :aria-label="t('gui.designer.center.discard.title')"
    @close="emit('close')"
  >
    <template #header="{ titleId }">
      <div class="card-discard-header">
        <h2 :id="titleId" class="card-discard-title" data-test="card-discard-title">{{ t('gui.designer.center.discard.title') }}</h2>
      </div>
    </template>
    <template #default="{ descriptionId }">
      <div
        v-if="dialog"
        :id="descriptionId"
        class="card-discard-body"
        data-test="card-discard"
        :data-phase="dialog.phase"
        :data-action="dialog.action"
        :data-node-id="dialog.nodeId"
        :aria-busy="running ? 'true' : undefined"
      >
        <template v-if="dialog.action === 'discard'">
          <p class="card-discard-label" data-test="card-discard-card">{{ t('gui.designer.center.discard.confirm_line', { card: cardTitle }) }}</p>
          <ul class="card-discard-facts">
            <li>{{ t('gui.designer.center.discard.keep_line') }}</li>
            <li>{{ t('gui.designer.center.discard.flow_line') }}</li>
            <li>{{ t('gui.designer.center.discard.undo_line') }}</li>
          </ul>
          <label class="card-discard-reason">
            <span>{{ t('gui.designer.center.discard.reason_label') }}</span>
            <textarea
              v-model="reason"
              rows="2"
              maxlength="500"
              :disabled="running"
              :placeholder="t('gui.designer.center.discard.reason_placeholder')"
              data-test="card-discard-reason"
            />
          </label>
        </template>
        <p v-if="dialog.phase === 'failed'" class="card-discard-error" role="alert" data-test="card-discard-error">{{ failureText }}</p>
      </div>
    </template>
    <template #footer>
      <div class="card-discard-actions">
        <template v-if="dialog?.action === 'discard'">
          <Button variant="secondary" :disabled="running" data-test="card-discard-cancel" @click="emit('close')">
            {{ t('gui.designer.center.discard.cancel') }}
          </Button>
          <Button variant="danger" :loading="running" data-test="card-discard-confirm" @click="emit('confirm', reason)">
            {{ t('gui.designer.center.discard.confirm') }}
          </Button>
        </template>
        <Button v-else variant="primary" data-test="card-discard-close" @click="emit('close')">
          {{ t('gui.designer.center.discard.close') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Input: the session's dialog (designerCenterSession `cardDiscard`) and the Flow's card titles (node key -> title).
// Output: `confirm` (with the reason typed, maybe empty) and `close`. Never calls an API itself.
import { computed, ref, watch, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../components/ui/Button.vue'
import ModalShell from '../../../../components/ui/ModalShell.vue'
import type { FlowCardDiscardDialog } from '../designerCenterSession'

const props = defineProps<{
  dialog: DeepReadonly<FlowCardDiscardDialog> | null
  titles: ReadonlyMap<string, string>
}>()

const emit = defineEmits<{ confirm: [reason: string]; close: [] }>()

const { t, te } = useI18n()

const reason = ref('')
// a new confirmation starts with an empty reason; a refused one keeps what was typed.
watch(() => props.dialog?.seq, () => { reason.value = '' })

const running = computed(() => props.dialog?.phase === 'running')
const cardTitle = computed(() => {
  // a multi-selection's confirmation names every card it discards.
  const nodeIds = props.dialog?.nodeIds?.length ? props.dialog.nodeIds : [props.dialog?.nodeId ?? '']
  return nodeIds.map((nodeId) => props.titles.get(nodeId) || nodeId).join(', ')
})

/** The code's sentence, else the server's own message (x-locale), else the common one. */
const failureText = computed(() => {
  const dialog = props.dialog
  if (!dialog) return ''
  const key = dialog.errorCode ? `gui.designer.center.discard.refusals.${dialog.errorCode}` : ''
  if (key && te(key)) return t(key)
  if (dialog.errorMessage) return dialog.errorMessage
  return t(dialog.action === 'cancel' ? 'gui.designer.center.discard.cancel_failed' : 'gui.designer.center.discard.failed')
})
</script>

<style scoped>
.card-discard-header {
  padding: 20px 24px 0;
}

.card-discard-title {
  margin: 0;
  color: var(--fg2-text);
  font-size: 16px;
  font-weight: 650;
}

.card-discard-body {
  padding: 12px 0;
  color: var(--fg2-text);
  font-size: 13px;
  line-height: 1.6;
}

.card-discard-label {
  margin: 0 0 8px;
  font-weight: 650;
}

.card-discard-facts {
  margin: 0 0 12px;
  padding-left: 20px;
  color: var(--fg2-muted);
}

.card-discard-reason {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.card-discard-reason textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 6px 8px;
  border: 1px solid var(--fg2-field-line, var(--fg2-border, #c8c8c8));
  border-radius: 6px;
  background: var(--fg2-field, var(--fg2-surface, transparent));
  color: inherit;
  font: inherit;
  resize: vertical;
}

.card-discard-error {
  margin: 10px 0 0;
  color: var(--fg2-status-danger-fg);
}

.card-discard-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 16px 24px 20px;
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .card-discard-reason textarea { border-radius: 8px; }
</style>
