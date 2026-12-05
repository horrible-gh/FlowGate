<template>
  <div class="dfx-root" :aria-label="t('gui.designer.file_explorer.root_label')" :title="commit ?? undefined" data-test="dfx-root">
    <ExplorerIcon class="dfx-root-ico" name="project" />
    <span class="dfx-root-name" data-test="dfx-root-name">{{ projectName }}</span>
    <span v-if="branch" class="dfx-root-branch" data-test="dfx-root-branch">{{ branch }}</span>
    <span v-if="shortCommit" class="dfx-root-commit" data-test="dfx-root-commit">{{ shortCommit }}</span>
  </div>
</template>

<script setup lang="ts">
// Project root line on top of the file tree: project name, the Flow's work branch and its commit.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import ExplorerIcon from '@/components/explorer/ExplorerIcon.vue'

const props = defineProps<{ projectName: string; branch?: string | null; commit?: string | null }>()
const { t } = useI18n()

const shortCommit = computed(() => (props.commit ? props.commit.slice(0, 7) : ''))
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

.dfx-root-branch,
.dfx-root-commit {
  flex: none;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  color: var(--fg2-muted-2);
}

.dfx-root-branch {
  overflow: hidden;
  flex: 0 1 auto;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* F91-13: a 34px row on touch screens, like the file and folder rows. */
@media (pointer: coarse) {
  .dfx-root {
    min-height: 34px;
  }
}
</style>
