<template>
  <Teleport to="body">
    <div v-if="notice" class="designer-restore-notice" role="status" aria-live="polite" :style="{ zIndex }" data-test="designer-restore-notice">
      <strong class="designer-restore-notice-line">{{ notice.title }}</strong>
      <span class="designer-restore-notice-line">{{ notice.summary }}</span>
      <span v-if="notice.dropped" class="designer-restore-notice-line is-muted">{{ notice.dropped }}</span>
      <span class="designer-restore-notice-actions">
        <Button size="sm" variant="secondary" data-test="designer-restore-close-tabs" @click="emit('close-tabs')">{{ t('gui.designer.shell.restore_notice.close_tabs') }}</Button>
      </span>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// F148-6: the bottom-right notice after a restore from localStorage (useDesignerRestore `notice`); its only control is
// [탭 모두 닫기].
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../components/ui/Button.vue'
import { allocateOverlayZIndex } from '../../../core/overlay/zIndex'

const props = defineProps<{ notice: { title: string; summary: string; dropped: string | null } | null }>()
const emit = defineEmits<{ 'close-tabs': [] }>()
const { t } = useI18n()

const zIndex = ref(0)
watch(() => props.notice !== null, (shown) => {
  if (shown) zIndex.value = allocateOverlayZIndex()
}, { immediate: true })
</script>

<style scoped>
.designer-restore-notice {
  position: fixed;
  right: 20px;
  bottom: 20px;
  min-width: 240px;
  max-width: 360px;
  padding: 10px 12px;
  border-radius: var(--fg2-control-radius);
  border: 1px solid var(--fg2-line-strong);
  border-left: 3px solid var(--fg2-status-success-border);
  background: linear-gradient(var(--fg2-status-success-bg), var(--fg2-status-success-bg)), var(--fg2-panel);
  box-shadow: 0 12px 32px rgba(2, 6, 12, 0.6);
  color: var(--fg2-status-success-fg);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.designer-restore-notice-line {
  display: block;
}

.designer-restore-notice-line.is-muted {
  color: var(--fg2-muted);
}

.designer-restore-notice-actions {
  display: flex;
  gap: 6px;
  margin-top: 6px;
}
</style>
