<template>
  <ModalShell :open="open" size="md" @close="emit('close')">
    <template #header="{ titleId }">
      <div class="dialog-header">
        <h2 :id="titleId" class="dialog-title">{{ t('gui.ai.evaluation.new_evaluation') }}</h2>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import ModalShell from '@/components/ui/ModalShell.vue'
import type { AiEvaluationBatchResult, AiEvaluationSet, ProviderItem } from '../types'

defineProps<{
  open: boolean
  providers: ProviderItem[]
  sets: AiEvaluationSet[]
  canManage: boolean
  mode: 'new' | 'edit' | 'add_ai'
  presetSetId?: string | null
}>()

const emit = defineEmits<{
  close: []
  started: [result: AiEvaluationBatchResult]
  saved: [set: AiEvaluationSet]
}>()

const { t } = useI18n()
</script>

<style scoped>
.dialog-header {
  padding: 16px 20px 12px;
  border-bottom: 1px solid var(--fg2-line);
}

.dialog-title {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}
</style>
