<template>
  <div class="dfx-root" :aria-label="t('gui.designer.file_explorer.root_label')" data-test="dfx-root">
    <ExplorerIcon class="dfx-root-ico" name="project" />
    <span class="dfx-root-name" data-test="dfx-root-name">{{ projectName }}</span>
  </div>
</template>

<script setup lang="ts">
// Project root line on top of the file tree: the project icon and name only (F152 dropped the gray
// branch / commit text).
import { useI18n } from 'vue-i18n'
import ExplorerIcon from '@/components/explorer/ExplorerIcon.vue'

defineProps<{ projectName: string }>()
const { t } = useI18n()
</script>

<style scoped>
.dfx-root {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 26px;
  margin: 2px 4px 0;
  padding: 0 8px;
  font-size: 12px;
  color: var(--fg2-text);
}

.dfx-root-ico {
  flex: none;
  color: var(--fg2-blue);
}

.dfx-root-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}

/* F91-13: a 34px row on touch screens, like the file and folder rows. */
@media (pointer: coarse) {
  .dfx-root {
    min-height: 34px;
  }
}
</style>
