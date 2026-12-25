<template>
  <!-- One subflow of a Flow, one level under it: a click (or Enter / Space) opens its inside. The right end says how far it
       is (done / total) with an icon for running, waiting for a person and conflict. -->
  <ExplorerRowFrame
    :row-id="subflow.nodeKey"
    :level="4"
    :label="subflow.ref ? `${subflow.ref} ${subflow.name}` : subflow.name"
    :expandable="false"
    :expanded="false"
    :selected="false"
    :active="active"
    test-id="project-explorer-subflow"
    @select="emit('open', subflow)"
    @activate="emit('open', subflow)"
    :data-subflow-drop="subflow.nodeKey"
    :data-subflow-flow="flowId"
    @contextmenu.stop.prevent="emit('context', $event)"
  >
    <svg class="subflow-icon" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
      <path :d="SUBFLOW_ICON" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
    <span v-if="subflow.ref" class="subflow-number">{{ subflow.ref }}</span>
    <span class="subflow-label" data-test="project-explorer-label">{{ subflow.name }}</span>
    <span class="subflow-progress">
      <svg
        v-if="mark"
        class="subflow-state"
        :class="[`subflow-state--${mark.tone}`, { 'is-spinning': mark.tone === 'info' }]"
        viewBox="0 0 24 24"
        width="13"
        height="13"
        role="img"
        :aria-label="mark.label"
        data-test="project-explorer-subflow-state"
        :data-state="subflow.state"
      >
        <title>{{ mark.label }}</title>
        <path :d="mark.icon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
      <span data-test="project-explorer-subflow-progress">{{ subflow.done }}/{{ subflow.cards }}</span>
    </span>
  </ExplorerRowFrame>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { FlowSubflowSummary } from '@/features/project'
import ExplorerRowFrame from './ExplorerRowFrame.vue'

const props = defineProps<{
  subflow: FlowSubflowSummary
  /** The Flow it is one of (cards dragged on that Flow's Canvas can be dropped here). */
  flowId: string
  /** Its inside is what the Designer shows. */
  active: boolean
}>()

const emit = defineEmits<{ open: [subflow: FlowSubflowSummary]; context: [event: MouseEvent] }>()

const { t } = useI18n()

const SUBFLOW_ICON = 'M12 3l8 4-8 4-8-4 8-4Z M4 12l8 4 8-4M4 17l8 4 8-4'
const RUNNING_ICON = 'M12 3a9 9 0 1 0 9 9'
const MARKS: ReadonlyMap<string, { icon: string; tone: 'info' | 'warning' | 'danger' }> = new Map([
  ['running', { icon: RUNNING_ICON, tone: 'info' as const }],
  ['merging', { icon: RUNNING_ICON, tone: 'info' as const }],
  ['intervention', { icon: 'M12 3L2 21h20L12 3z M12 9v5 M12 17h.01', tone: 'warning' as const }],
  ['conflict', { icon: 'M6 3v5l12 8v5 M18 3v5L6 16v5 M3 3h6 M15 3h6', tone: 'danger' as const }],
])
const mark = computed(() => {
  const found = MARKS.get(props.subflow.state)
  return found ? { ...found, label: t(`gui.designer.center.subflow.states.${props.subflow.state}`) } : null
})
</script>

<style scoped>
[data-drop-state='ok'] :deep(.explorer-row) {
  outline: 2px solid #b5d143;
  outline-offset: -2px;
  background: rgba(181, 209, 67, 0.14);
}

[data-drop-state='no'] :deep(.explorer-row) {
  outline: 2px solid #ff6478;
  outline-offset: -2px;
}

.subflow-icon {
  flex: none;
  color: #b5d143;
}

.subflow-number {
  flex: none;
  font-family: var(--fg2-font-mono, ui-monospace, SFMono-Regular, Consolas, monospace);
  font-size: var(--fg2-theme-fs-xs, 11.5px);
  font-weight: 400;
  color: var(--fg2-muted-2);
}

.subflow-label {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.subflow-progress {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 5px;
  margin-left: auto;
  font-size: 11px;
  font-weight: 400;
  font-variant-numeric: tabular-nums;
  color: var(--fg2-muted);
}

.subflow-state {
  flex: none;
}

.subflow-state--info { color: var(--fg2-status-info-fg); }
.subflow-state--warning { color: var(--fg2-status-warning-fg); }
.subflow-state--danger { color: var(--fg2-status-danger-fg); }

.subflow-state.is-spinning {
  animation: subflow-spin 1.1s linear infinite;
}

@media (prefers-reduced-motion: reduce) {
  .subflow-state.is-spinning { animation: none; }
}

@keyframes subflow-spin {
  to { transform: rotate(360deg); }
}
</style>
