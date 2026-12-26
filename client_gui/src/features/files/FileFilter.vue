<template>
  <div class="dfx-filter">
    <div class="dfx-filter-tabs" role="tablist" :aria-label="t('gui.designer.file_explorer.filter_label')">
      <button
        type="button"
        role="tab"
        class="dfx-filter-tab"
        data-test="dfx-filter-all"
        :class="{ 'dfx-filter-tab--on': modelValue === 'all' }"
        :aria-selected="modelValue === 'all'"
        @click="$emit('update:modelValue', 'all')"
      >{{ t('gui.designer.file_explorer.filter_all') }}</button>
      <button
        type="button"
        role="tab"
        class="dfx-filter-tab"
        data-test="dfx-filter-changed"
        :class="{ 'dfx-filter-tab--on': modelValue === 'changed', 'dfx-filter-tab--merged': basis?.merged }"
        :aria-selected="modelValue === 'changed'"
        @click="$emit('update:modelValue', 'changed')"
      >
        {{ t(basis?.merged ? 'gui.designer.file_explorer.filter_merged' : 'gui.designer.file_explorer.filter_changed') }}
        <span v-if="changes.kind === 'ready'" class="dfx-filter-count" data-test="dfx-changed-count">{{ changedCount }}</span>
        <span v-else-if="baseWarn" class="dfx-filter-count dfx-filter-count--warn" data-test="dfx-changed-unknown">?</span>
      </button>
    </div>
    <span
      v-if="basis"
      class="dfx-filter-parent"
      data-test="dfx-parent-branch"
      :title="t('gui.designer.file_explorer.base_label', { branch: basis.base })"
    >
      <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
        <circle cx="4.5" cy="3.5" r="1.7" />
        <circle cx="4.5" cy="12.5" r="1.7" />
        <circle cx="11.5" cy="5" r="1.7" />
        <path d="M4.5 5.2v5.6M11.5 6.7c0 2.6-7 1.6-7 4.1" />
      </svg>
      <span class="dfx-filter-parent-name"><span v-if="parentPrefix" class="dfx-filter-parent-prefix">{{ parentPrefix }}</span>{{ basis.base.slice(parentPrefix.length) }}</span>
    </span>
    <span v-if="baseWarn" class="dfx-filter-base" data-test="dfx-base-label">{{ baseText }}</span>
  </div>
</template>

<script setup lang="ts">
// all / Changed filter and the Flow's parent branch the change list was compared with. Changed reads
// Merged once the Flow is all merged there. A count and the branch are only ever shown for a confirmed
// comparison; a warning label takes the branch's place when it is unresolved or the comparison failed.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ChangeState, ExplorerFilter } from './fileExplorerModel'

const props = defineProps<{ modelValue: ExplorerFilter; changes: ChangeState }>()
defineEmits<{ 'update:modelValue': [value: ExplorerFilter] }>()
const { t } = useI18n()

const changedCount = computed(() =>
  props.changes.kind === 'ready' ? Object.keys(props.changes.statuses).length : 0,
)
const baseWarn = computed(() => props.changes.kind === 'unresolved' || props.changes.kind === 'error')
const basis = computed(() => (props.changes.kind === 'ready' ? props.changes.basis : null))
// Left out on a narrow toolbar (see the container query).
const FEATURE_PREFIX = 'feature/'
const parentPrefix = computed(() => (basis.value?.base.startsWith(FEATURE_PREFIX) ? FEATURE_PREFIX : ''))
const baseText = computed(() =>
  props.changes.kind === 'unresolved'
    ? t('gui.designer.file_explorer.base_unresolved')
    : t('gui.designer.file_explorer.changes_failed_short'),
)
</script>

<style scoped>
.dfx-filter {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.dfx-filter-tabs {
  display: inline-flex;
  flex: none;
  padding: 2px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
}

.dfx-filter-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border: none;
  border-radius: var(--fg2-control-radius-sm);
  font-size: 12px;
  white-space: nowrap;
  color: var(--fg2-muted);
  background: transparent;
  cursor: pointer;
}

/* Phones and tablets: 32px tabs; the touch area grows 6px up and down (44px), not sideways (the tabs touch). */
html[data-device]:not([data-device='desktop']) .dfx-filter-tab {
  position: relative;
  min-height: 32px;
  padding: 0 12px;
}

html[data-device]:not([data-device='desktop']) .dfx-filter-tab::after {
  content: '';
  position: absolute;
  inset: -6px 0;
}

.dfx-filter-tab:hover {
  color: var(--fg2-text);
}

.dfx-filter-tab--on {
  color: var(--fg2-text);
  background: var(--fg2-selected, var(--fg2-status-info-bg));
  box-shadow: inset 0 0 0 1px var(--fg2-status-info-border);
}

.dfx-filter-count {
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  color: var(--fg2-status-info-fg);
}

.dfx-filter-count--warn {
  color: var(--fg2-status-warning-fg);
}

.dfx-filter-tab--merged,
.dfx-filter-tab--merged:hover,
.dfx-filter-tab--merged .dfx-filter-count {
  color: var(--fg2-status-success-fg);
}

.dfx-filter-tab--merged.dfx-filter-tab--on {
  background: var(--fg2-status-success-bg);
  box-shadow: inset 0 0 0 1px var(--fg2-status-success-border);
}

.dfx-filter-parent {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  height: 24px;
  padding: 0 8px 0 5px;
  border-radius: var(--fg2-control-radius-sm);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--fg2-theme-fs-xs, 11.5px);
  font-weight: 600;
  color: var(--fg2-status-info-fg);
  background: var(--fg2-status-info-bg);
}

.dfx-filter-parent svg {
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.4;
  stroke-linecap: round;
}

.dfx-filter-parent-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dfx-filter-parent-prefix {
  display: none;
}

/* The toolbar is the container (FileExplorerToolbar). */
@container (min-width: 430px) {
  .dfx-filter-parent-prefix {
    display: inline;
  }
}

.dfx-filter-base {
  margin-left: auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--fg2-status-warning-fg);
}
</style>
