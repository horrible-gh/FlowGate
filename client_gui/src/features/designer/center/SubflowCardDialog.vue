<template>
  <!-- The window of a subflow card: its removal with the cards inside (one line and two buttons), or its name. -->
  <ModalShell :open="dialog !== null" size="sm" :aria-label="label" @close="emit('close')">
    <template #default>
      <form v-if="dialog" class="subflow-dialog" data-test="subflow-dialog" :data-kind="dialog.kind" @submit.prevent="save">
        <p v-if="dialog.kind === 'remove'" data-test="subflow-dialog-line">{{ label }}</p>
        <input
          v-else
          v-model="name"
          type="text"
          :aria-label="label"
          :aria-invalid="checked.refusal === 'title_too_long' || undefined"
          data-test="subflow-dialog-name"
        />
      </form>
    </template>
    <template #footer>
      <div class="subflow-dialog-actions">
        <Button variant="secondary" data-test="subflow-dialog-cancel" @click="emit('close')">{{ t('gui.designer.center.subflow.cancel') }}</Button>
        <Button v-if="dialog?.kind === 'remove'" variant="danger" data-test="subflow-dialog-remove" @click="emit('confirm')">
          {{ t('gui.designer.center.subflow.remove') }}
        </Button>
        <Button v-else variant="primary" :disabled="checked.refusal !== null" data-test="subflow-dialog-save" @click="save">
          {{ t('gui.designer.center.subflow.save') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Input: the session's open window of a subflow card. Output: `confirm` (with the name typed) and `close`.
import { computed, ref, watch, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../components/ui/Button.vue'
import ModalShell from '../../../components/ui/ModalShell.vue'
import type { SubflowDialog } from './designerCenterSession'
import { checkNodeTitle } from './graph/nodeTitle'

const props = defineProps<{ dialog: DeepReadonly<SubflowDialog> | null }>()
const emit = defineEmits<{ confirm: [name?: string]; close: [] }>()

const { t } = useI18n()

const name = ref('')
watch(() => props.dialog, (dialog) => { name.value = dialog?.title ?? '' }, { immediate: true })
const checked = computed(() => checkNodeTitle(name.value))
const label = computed(() => (props.dialog?.kind === 'remove'
  ? t('gui.designer.center.subflow.remove_cards', { count: props.dialog.count })
  : t('gui.designer.center.subflow.rename')))

function save() {
  if (props.dialog?.kind === 'rename' && checked.value.refusal === null) emit('confirm', checked.value.value)
}
</script>

<style scoped>
.subflow-dialog {
  padding: 20px 0 4px;
  color: var(--fg2-text);
  font-size: 14px;
}

.subflow-dialog p {
  margin: 0;
  font-weight: 650;
}

.subflow-dialog input {
  width: 100%;
  box-sizing: border-box;
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 7px;
  background: transparent;
  color: inherit;
  font: inherit;
}

.subflow-dialog input:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.subflow-dialog input[aria-invalid='true'] {
  border-color: var(--fg2-status-danger-fg);
}

.subflow-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 24px 20px;
}
</style>
