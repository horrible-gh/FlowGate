<template>
  <!-- The window of a subflow card: its removal with the cards inside (one line and two buttons), or its name. The name
       window has the look of the Flow rename window: a titled head with its badge and close button, two wide buttons. -->
  <ModalShell
    :open="dialog !== null"
    :size="renaming ? 'md' : 'sm'"
    :surface-class="renaming ? 'subflow-rename-surface' : undefined"
    :aria-label="label"
    @close="emit('close')"
  >
    <template #header="{ titleId }">
      <div v-if="renaming" class="subflow-dialog-head">
        <span class="subflow-dialog-badge" aria-hidden="true"><LineIcon name="pencil" /></span>
        <h2 :id="titleId" class="subflow-dialog-title" data-test="subflow-dialog-title">{{ label }}</h2>
        <IconButton
          :label="t('gui.common.close')"
          :title="t('gui.common.close')"
          variant="ghost"
          size="sm"
          class="subflow-dialog-close"
          data-test="subflow-dialog-close"
          @click="emit('close')"
        ><LineIcon name="x" /></IconButton>
      </div>
    </template>
    <template #default>
      <form v-if="dialog" class="subflow-dialog" data-test="subflow-dialog" :data-kind="dialog.kind" @submit.prevent="save">
        <p v-if="dialog.kind === 'remove'" data-test="subflow-dialog-line">{{ label }}</p>
        <Input
          v-else
          v-model="name"
          :aria-label="label"
          :invalid="checked.refusal === 'title_too_long'"
          data-modal-autofocus
          data-test="subflow-dialog-name"
        />
      </form>
    </template>
    <template #footer>
      <div class="subflow-dialog-actions" :class="{ 'is-wide': renaming }">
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
import IconButton from '../../../components/ui/IconButton.vue'
import Input from '../../../components/ui/Input.vue'
import LineIcon from '../../../components/ui/LineIcon.vue'
import ModalShell from '../../../components/ui/ModalShell.vue'
import type { SubflowDialog } from './designerCenterSession'
import { checkNodeTitle } from './graph/nodeTitle'

const props = defineProps<{ dialog: DeepReadonly<SubflowDialog> | null }>()
const emit = defineEmits<{ confirm: [name?: string]; close: [] }>()

const { t } = useI18n()

const name = ref('')
watch(() => props.dialog, (dialog) => { name.value = dialog?.title ?? '' }, { immediate: true })
const checked = computed(() => checkNodeTitle(name.value))
const renaming = computed(() => props.dialog?.kind === 'rename')
const label = computed(() => (props.dialog?.kind === 'remove'
  ? t('gui.designer.center.subflow.remove_cards', { count: props.dialog.count })
  : t('gui.designer.center.subflow.rename')))

function save() {
  if (props.dialog?.kind === 'rename' && checked.value.refusal === null) emit('confirm', checked.value.value)
}
</script>

<style scoped>
:global(.ui-modal-surface.ui-modal-surface--md.subflow-rename-surface) {
  max-width: 460px;
  background: var(--fg2-pop-surface);
  border-radius: var(--fg2-pop-radius);
  box-shadow: var(--fg2-pop-shadow);
}

.subflow-dialog-head {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 24px 52px 0 24px;
}

.subflow-dialog-badge {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: rgba(75, 163, 255, 0.14);
  color: #8fc8ff;
}

.subflow-dialog-badge :deep(svg) {
  width: 18px;
  height: 18px;
}

.subflow-dialog-title {
  margin: 0;
  color: var(--fg2-text);
  font-size: 16px;
  font-weight: 700;
}

.subflow-dialog-close {
  position: absolute;
  top: 14px;
  right: 14px;
  color: var(--fg2-text-3);
}

.subflow-dialog {
  padding: 20px 0 4px;
  color: var(--fg2-text);
  font-size: 14px;
}

.subflow-dialog[data-kind='rename'] {
  padding: 10px 0 18px;
}

.subflow-dialog p {
  margin: 0;
  font-weight: 650;
}

.subflow-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 24px 20px;
}

.subflow-dialog-actions.is-wide {
  gap: 10px;
  padding: 4px 24px 24px;
}

.subflow-dialog-actions.is-wide > :deep(.ui-btn) {
  flex: 1;
  height: 40px;
  border-radius: var(--fg2-inset-radius);
}
</style>
