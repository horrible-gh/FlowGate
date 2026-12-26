<template>
  <div class="project-list-wrap">
    <LoadingState v-if="loading" :label="t('gui.project.list.loading')" />
    <ErrorState
      v-else-if="error !== null"
      :title="t('gui.project.list.load_failed')"
      :message="error || undefined"
    >
      <template #action>
        <Button variant="secondary" size="sm" @click="emit('retry')">{{ t('gui.common.retry') }}</Button>
      </template>
    </ErrorState>
    <EmptyState
      v-else-if="projects.length === 0 && !hasAnyProjects"
      :title="t('gui.project.list.empty_title')"
      :description="t('gui.project.list.empty_description')"
    />
    <EmptyState
      v-else-if="projects.length === 0"
      :title="t('gui.project.list.no_match_title')"
      :description="t('gui.project.list.no_match_description')"
    />
    <ul v-else class="project-list" :aria-label="t('gui.project.list.aria')">
      <ProjectRow
        v-for="project in projects"
        :key="project.id"
        :project="project"
        :selected="project.id === selectedId"
        :opened="openIds.includes(project.id)"
        @select="emit('select', $event)"
        @open="emit('open', $event)"
      />
    </ul>
  </div>
</template>

<script setup lang="ts">
// Active Project list surface. Owns only which visual state to
// render for the list it is handed -- loading/error/empty(no projects)/empty(no search
// results)/rows -- using the existing domain-free LoadingState/ErrorState/EmptyState
//. `hasAnyProjects` lets ProjectDialog distinguish "no Project exists
// at all" from "search matched nothing" with two different EmptyState messages (the design
// ) without this component knowing about search itself -- ProjectDialog
// already filtered `projects` before handing it here.
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import LoadingState from '../../components/ui/LoadingState.vue'
import ProjectRow from './ProjectRow.vue'
import type { Project } from './types'

withDefaults(defineProps<{
  projects: Project[]
  loading: boolean
  error: string | null
  hasAnyProjects: boolean
  selectedId: string | null
  /** the open Projects (marked 「열림」). */
  openIds?: readonly string[]
}>(), { openIds: () => [] })

const emit = defineEmits<{ retry: []; select: [project: Project]; open: [project: Project] }>()

const { t } = useI18n()
</script>

<style scoped>
.project-list-wrap {
  /* Header/Footer stay fixed (rendered outside ModalShell's scroll container); only this
     region scrolls internally, capped by viewport height rather than the mockup's fixed
     680px. `flex: 1` also lets it fill available space whenever an
     ancestor happens to be a flex column with room to give. */
  flex: 1;
  min-height: 0;
  max-height: min(50vh, 440px);
  overflow: auto;
}

.project-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0 2px 2px 0;
  list-style: none;
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .project-list-wrap :deep(.ui-empty-state-title),
:where(:root[data-flowgate-theme]) .project-list-wrap :deep(.ui-error-state-title) { font-size: 13px; }
</style>
