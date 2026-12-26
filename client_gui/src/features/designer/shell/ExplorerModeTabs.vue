<template>
  <!-- Left Dock header: a one-line 「프로젝트」 title with the collapse button on its right.
       The title is plain text, not a tab: nothing here can be chosen. `disabled` (no work target
       yet) keeps the row on screen but makes the collapse button unavailable and dims the row, as
       the confirmed initial-state design draws the left navigation. -->
  <header class="explorer-mode-header" :class="{ 'is-unavailable': disabled }" data-test="designer-explorer-header">
    <span class="explorer-mode-title" data-test="designer-explorer-title">{{ t('gui.designer.shell.mode_project') }}</span>
    <IconButton
      class="explorer-mode-collapse"
      size="sm"
      :label="t('gui.designer.shell.collapse_left')"
      :title="t('gui.designer.shell.collapse_left')"
      :disabled="disabled"
      data-test="designer-left-collapse"
      @click="emit('collapse')"
    >
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M10 4L6 8l4 4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </IconButton>
  </header>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import IconButton from '../../../components/ui/IconButton.vue'

withDefaults(
  defineProps<{
    /** True while the Designer has no work target. */
    disabled?: boolean
  }>(),
  { disabled: false },
)

const emit = defineEmits<{ collapse: [] }>()

const { t } = useI18n()
</script>

<style scoped>
.explorer-mode-header {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  padding: 0 4px 0 6px;
  border-bottom: 1px solid var(--fg2-line);
}

/* Title text only: no border, background or pointer cursor, so it does not look pressable. */
.explorer-mode-title {
  flex: 1 1 auto;
  min-width: 0;
  box-sizing: border-box;
  padding: 4px 4px;
  line-height: var(--fg2-control-h-md);
  font-weight: 600;
  color: var(--fg2-text);
  cursor: default;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.explorer-mode-collapse {
  flex: none;
}

/* No work target (confirmed design v7): dimmed and unavailable. */
.explorer-mode-header.is-unavailable {
  opacity: 0.46;
  filter: saturate(0.55);
  user-select: none;
}

/* FlowGate theme (theme.css): the row's height is the line height's, so the smaller name moves nothing. */
:where(:root[data-flowgate-theme]) .explorer-mode-title { font-size: 13px; }
</style>
