<template>
  <div ref="row" class="mchips">
    <Tabs :model-value="modelValue" :tabs="tabs" :aria-label="label" @change="emit('update:modelValue', $event)" />
  </div>
</template>

<script setup lang="ts">
// The buttons above a More screen that switch between its parts. Wider than the screen, only this row moves sideways.
import { nextTick, onMounted, ref, watch } from 'vue'
import Tabs, { type TabItem } from '@/components/ui/Tabs.vue'

const props = defineProps<{ modelValue: string; tabs: TabItem[]; label: string }>()
const emit = defineEmits<{ 'update:modelValue': [key: string] }>()

const row = ref<HTMLElement | null>(null)

/** The open part's button is always in sight. */
function reveal(): void {
  const box = row.value
  const active = box?.querySelector<HTMLElement>('[aria-selected="true"]')
  if (!box || !active) return
  box.scrollLeft = active.offsetLeft - (box.clientWidth - active.offsetWidth) / 2
}

onMounted(reveal)
watch(() => props.modelValue, () => { void nextTick(reveal) })
</script>

<style scoped>
.mchips {
  position: relative;
  flex: none;
  overflow-x: auto;
  overflow-y: hidden;
  border-bottom: 1px solid var(--fg2-line);
  scrollbar-width: none;
}

.mchips::-webkit-scrollbar {
  display: none;
}

.mchips :deep(.ui-tabs) {
  width: max-content;
  gap: 8px;
  padding: 7px 12px;
  border-bottom: 0;
}

/* 32px buttons; the transparent ::after keeps a 44px touch area. */
.mchips :deep(.ui-tabs .ui-tab) {
  position: relative;
  min-height: 32px;
  padding: 0 13px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-pill);
  white-space: nowrap;
}

.mchips :deep(.ui-tabs .ui-tab::after) {
  content: '';
  position: absolute;
  inset: -7px -5px;
}

.mchips :deep(.ui-tabs .ui-tab.is-active) {
  border-color: var(--fg2-status-info-border);
  background: var(--fg2-status-info-bg);
}
</style>
