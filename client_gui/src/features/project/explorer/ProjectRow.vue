<template>
  <!-- v0.2 Project root. Single click selects it and opens or closes its Group list
       (#5; a double click toggles once); Enter / the caret / Left-Right
       open or close it too. -->
  <ExplorerRowFrame
    :row-id="project.id"
    :level="1"
    :label="project.name"
    :expandable="true"
    :expanded="expanded"
    :selected="selected"
    :active="active"
    test-id="project-explorer-project"
    @select="emit('select', project)"
    @activate="emit('toggle', project.id)"
    @toggle="emit('toggle', project.id)"
  >
    <ExplorerIcon class="row-icon" name="project" />
    <span class="row-label" data-test="project-explorer-label">{{ project.name }}</span>
    <button
      v-if="menu"
      type="button"
      class="row-menu"
      tabindex="-1"
      :aria-label="t('gui.designer.project_explorer.project_menu')"
      :title="t('gui.designer.project_explorer.project_menu')"
      aria-haspopup="menu"
      data-test="project-explorer-project-menu"
      @click.stop="emit('menu', $event)"
      @dblclick.stop
    >⋯</button>
    <template #children>
      <slot />
    </template>
  </ExplorerRowFrame>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import ExplorerIcon from '@/components/explorer/ExplorerIcon.vue'
import ExplorerRowFrame from './ExplorerRowFrame.vue'
import type { ExplorerProject } from './projectExplorerTree'

defineProps<{
  project: ExplorerProject
  expanded: boolean
  selected: boolean
  /** the active tab's Project (left band). */
  active?: boolean
  /** draw the root's ⋯ menu button. */
  menu?: boolean
}>()

const emit = defineEmits<{
  select: [project: ExplorerProject]
  toggle: [id: string]
  menu: [event: MouseEvent]
}>()

const { t } = useI18n()
</script>

<style scoped>
.row-icon {
  color: var(--fg2-blue);
}

.row-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--fg2-text);
  font-weight: 650;
}

.row-menu {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}

.row-menu:hover {
  background: var(--fg2-field-line, rgba(255, 255, 255, 0.08));
  color: var(--fg2-text);
}

.row-menu:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
