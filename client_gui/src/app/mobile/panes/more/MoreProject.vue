<template>
  <MoreScreen v-if="!project" :title="t('title')" :back-label="t('back')" data-test="mobile-more-project" @back="emit('back')">
    <EmptyState v-if="access === 'denied'" :title="tg('gui.settings.projects.errors.forbidden')" />
    <LoadingState v-else-if="access === 'pending' || loading" :label="tg('gui.common.loading')" />
    <ErrorState v-else-if="error" :title="tg(`gui.settings.projects.errors.${error.kind}`)" :message="error.message">
      <template #action>
        <Button variant="secondary" size="sm" @click="load">{{ tg('gui.common.retry') }}</Button>
      </template>
    </ErrorState>
    <EmptyState v-else-if="lost" :title="tg('gui.settings.projects.session_lost')" />
    <EmptyState v-else-if="projects && !projects.length" :title="tg('gui.settings.projects.empty')" />
    <template v-else-if="projects">
      <Input
        v-model="query"
        class="mproj-search"
        type="search"
        autocomplete="off"
        :placeholder="tg('gui.project.dialog.search_placeholder')"
        :aria-label="tg('gui.project.dialog.search_aria')"
        data-test="mobile-more-project-search"
      />
      <EmptyState v-if="!rows.length" :title="tg('gui.settings.no_match')" />
      <MoreRows v-else :rows="rows" @select="open" />
    </template>
  </MoreScreen>
  <MoreScreen v-else fill :title="project.project_name" :back-label="t('up')" data-test="mobile-more-project-one" @back="openId = null">
    <div class="more-manage is-project">
      <MoreChips v-model="section" :tabs="tabs" :label="project.project_name" />
      <div class="more-manage-body" :data-section="shown">
        <ProjectMembersView v-if="shown === 'members'" :key="project.project_id" :project="project" compact />
        <component :is="READ_VIEWS[shown]" v-else :key="`${project.project_id}:${shown}`" :project="project" />
      </div>
      <div class="more-manage-foot">
        <Button variant="primary" :disabled="!project.is_active" data-test="mobile-more-project-flows" @click="showFlows(project)">{{ t('flows') }}</Button>
      </div>
    </div>
  </MoreScreen>
</template>

<script setup lang="ts">
// More › Projects: the projects by name, then one project's screens (the PC settings' own views). Which projects and
// screens are shown follows the PC's rules. Back goes to the list, then to More.
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import Input from '@/components/ui/Input.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import type { TabItem } from '@/components/ui/Tabs.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { settingsRequirementOf, settingsRequirementState } from '@/features/settings/access'
import { loadSettingsAccess } from '@/features/settings/capabilities'
import { PROJECT_SECTIONS, useProjectSections, type ProjectSection } from '@/features/settings/components/projectSections'
import { useProjectList } from '@/features/settings/components/useProjectList'
import '@/features/settings/settings.css'
import type { ProjectRow } from '@/features/settings/types'
import { useMobileContext } from '../../mobileContext'
import { useMobileMessages } from '../../mobileMessages'
import MoreChips from './MoreChips.vue'
import MoreRows, { type MoreRow } from './MoreRows.vue'
import MoreScreen from './MoreScreen.vue'
import './moreManage.css'
import { useMoreWindows } from './useMoreWindows'

const READ_VIEWS = {
  general: defineAsyncComponent(() => import('@/features/settings/views/ProjectGeneralReadView.vue')),
  paths: defineAsyncComponent(() => import('@/features/settings/views/ProjectPathsReadView.vue')),
  git: defineAsyncComponent(() => import('@/features/settings/views/ProjectGitReadView.vue')),
}
const ProjectMembersView = defineAsyncComponent(() => import('@/features/settings/views/ProjectMembersView.vue'))

const emit = defineEmits<{ back: [] }>()

const t = useMobileMessages('more_project', {
  ko: { title: '프로젝트', back: '더보기로', up: '프로젝트 목록으로', flows: '플로우 보기' },
  en: { title: 'Projects', back: 'Back to More', up: 'Back to Projects', flows: 'View flows' },
  ja: { title: 'プロジェクト', back: 'その他へ', up: 'プロジェクト一覧へ', flows: 'フローを表示' },
})

// The other wording is the PC's own.
const { t: tg } = useI18n()
const ctx = useMobileContext()
const projectStore = useProjectStore()
const { user, status } = useCurrentUser()
const { projects, loading, error, lost, load } = useProjectList()
const { sectionShown, defaultSection } = useProjectSections()
useMoreWindows()

// The rule of the PC's project screens (/settings/project).
const requirement = settingsRequirementOf('/settings/project')
const access = computed(() => {
  if (status.value === 'idle' || status.value === 'loading') return 'pending'
  return requirement ? settingsRequirementState(requirement) : 'allowed'
})
watch(
  () => `${user.value?.username ?? ''}|${access.value}`,
  () => {
    if (access.value !== 'allowed') return
    void load()
    void loadSettingsAccess()
  },
  { immediate: true },
)

const query = ref('')
const rows = computed<MoreRow[]>(() => {
  const q = query.value.trim().toLowerCase()
  return (projects.value ?? [])
    .filter((item) => !q || item.project_name.toLowerCase().includes(q))
    .map((item) => ({
      key: item.project_id,
      label: item.project_name,
      note: item.is_active ? undefined : tg('gui.settings.projects.inactive'),
      test: 'mobile-more-project-row',
    }))
})

const openId = ref<string | null>(null)
const section = ref<string>('general')
const project = computed(() => projects.value?.find((item) => item.project_id === openId.value) ?? null)
const sections = computed(() => PROJECT_SECTIONS.filter((item) => project.value && sectionShown(project.value.project_id, item.key)))
const tabs = computed<TabItem[]>(() => sections.value.map((item) => ({ key: item.key, label: tg(item.labelKey) })))
// The permissions may arrive after the project is opened: a section it does not offer is never shown.
const shown = computed<ProjectSection>(() =>
  sections.value.find((item) => item.key === section.value)?.key ?? defaultSection(project.value?.project_id ?? ''))
watch(shown, (key) => { section.value = key })

function open(id: string): void {
  openId.value = id
  section.value = defaultSection(id)
}

/** Opens the project as the PC's "Open in Designer" does and shows its flows; the one-shot open signal is for the Designer only. */
function showFlows(item: ProjectRow): void {
  if (!item.is_active) return
  projectStore.openRecentProject({ id: item.project_id, name: item.project_name })
  projectStore.takeExplicitOpen()
  ctx.keepFlowOf(item.project_id)
  ctx.showHome('flows')
}
</script>

<style scoped>
.mproj-search {
  width: 100%;
  margin-bottom: 12px;
}
</style>
