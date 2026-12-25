<template>
  <MoreScreen :title="t('title')" :back-label="t('back')" data-test="mobile-more-project" @back="emit('back')">
    <LoadingState v-if="projectStore.loading" :label="tg('gui.project.list.loading')" />
    <ErrorState v-else-if="projectStore.error !== null" :title="tg('gui.project.list.load_failed')" :message="projectStore.error || undefined">
      <template #action>
        <Button variant="secondary" size="sm" @click="projectStore.fetchProjects()">{{ tg('gui.common.retry') }}</Button>
      </template>
    </ErrorState>
    <EmptyState v-else-if="rows.length === 0" :title="tg('gui.project.list.empty_title')" />
    <MoreRows v-else plain :rows="rows" />
  </MoreScreen>
</template>

<script setup lang="ts">
// More › Projects: the names of the projects. The screens of one project are not on the phone yet, so a name opens nothing.
import { computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { useProjectStore } from '@/features/project'
import { useMobileMessages } from '../../mobileMessages'
import MoreRows from './MoreRows.vue'
import MoreScreen from './MoreScreen.vue'

const emit = defineEmits<{ back: [] }>()

const t = useMobileMessages('more_project', {
  ko: { title: '프로젝트', back: '더보기로' },
  en: { title: 'Projects', back: 'Back to More' },
  ja: { title: 'プロジェクト', back: 'その他へ' },
})

// Loading / error / empty wording is the PC project list's own.
const { t: tg } = useI18n()
const projectStore = useProjectStore()
const rows = computed(() => projectStore.projects.map((project) => ({ key: project.id, label: project.name, test: 'mobile-more-project-row' })))

onMounted(() => {
  void projectStore.fetchProjects()
})
</script>
