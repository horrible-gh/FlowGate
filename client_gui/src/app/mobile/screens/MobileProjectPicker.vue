<template>
  <div class="mpick" data-test="mobile-projects">
    <MobileHeader :title="t('title')" :back-label="t('back')" @back="ctx.showHome('home')">
      <Button v-if="canCreate" type="button" variant="primary" size="sm" class="mpick-new" data-test="mobile-project-new" @click="createOpen = true">
        {{ t('new_project') }}
      </Button>
    </MobileHeader>
    <!-- With no Project and no right to create one there is nothing to search: only the note shows. -->
    <div v-if="!noProjectsNoRight" class="mpick-search" data-test="mobile-project-search">
      <Input v-model="query" type="search" :placeholder="t('search')" :aria-label="t('search')" autocomplete="off" />
    </div>
    <div class="mpick-body">
      <p v-if="noProjectsNoRight" class="mpick-only-note" data-test="mobile-project-none">{{ t('none_no_right') }}</p>
      <template v-else>
        <ProjectList
          :projects="filtered"
          :loading="projectStore.loading"
          :error="projectStore.error"
          :has-any-projects="projectStore.projects.length > 0"
          :selected-id="selectedId"
          @retry="projectStore.fetchProjects()"
          @select="selectedId = $event.id"
          @open="open"
        />
        <p v-if="showLock" class="mpick-lock" data-test="mobile-project-lock">
          <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3.5" y="7" width="9" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" fill="none" stroke="currentColor" stroke-width="1.3" /></svg>
          {{ t('ask_admin') }}
        </p>
      </template>
    </div>
    <ProjectCreateDialog v-if="canCreate" :open="createOpen" @close="createOpen = false" @created="onCreated" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { ProjectCreateDialog, ProjectList, useProjectStore, type Project } from '@/features/project'
import MobileHeader from '../MobileHeader.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

const t = useMobileMessages('projects', {
  ko: {
    title: '프로젝트 열기',
    back: '홈으로',
    search: '프로젝트 이름, 설명 검색',
    new_project: '+ 새 프로젝트',
    ask_admin: '새 프로젝트는 관리자에게 요청하세요.',
    none_no_right: '프로젝트가 없습니다. 관리자에게 새 프로젝트 생성을 요청하세요.',
  },
  en: {
    title: 'Open project',
    back: 'Back to home',
    search: 'Search project name or description',
    new_project: '+ New project',
    ask_admin: 'Ask an administrator for a new project.',
    none_no_right: 'There are no projects. Ask an administrator to create one.',
  },
  ja: {
    title: 'プロジェクトを開く',
    back: 'ホームへ',
    search: 'プロジェクト名・説明を検索',
    new_project: '+ 新規プロジェクト',
    ask_admin: '新しいプロジェクトは管理者に依頼してください。',
    none_no_right: 'プロジェクトがありません。管理者に新しいプロジェクトの作成を依頼してください。',
  },
})

const ctx = useMobileContext()
const projectStore = useProjectStore()
const { user } = useCurrentUser()

// Creating a Project is the server's call: only an administrator (/auth/me) may, as on the PC.
const canCreate = computed(() => user.value?.isAdmin === true)
const loaded = computed(() => !projectStore.loading && projectStore.error === null)
const noProjectsNoRight = computed(() => loaded.value && !canCreate.value && projectStore.projects.length === 0)
const showLock = computed(() => loaded.value && !canCreate.value)

const query = ref('')
const selectedId = ref<string | null>(null)
const createOpen = ref(false)

const filtered = computed<Project[]>(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return projectStore.projects
  return projectStore.projects.filter(
    (p) => p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q) || p.description.toLowerCase().includes(q),
  )
})

function open(project: Project): void {
  projectStore.setCurrentProject(project)
  ctx.keepFlowOf(project.id)
  ctx.showHome('flows')
}

function onCreated(project: Project): void {
  createOpen.value = false
  query.value = ''
  selectedId.value = project.id
}

onMounted(() => {
  void projectStore.fetchProjects()
})
</script>

<style scoped>
.mpick {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mpick-new {
  flex: none;
  min-height: 44px;
}

.mpick-search {
  flex: none;
  padding: 10px 12px 6px;
}

.mpick-search :deep(.ui-input) {
  width: 100%;
}

.mpick-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0 12px 16px;
}

.mpick-body :deep(.project-list-wrap) {
  max-height: none;
  overflow: visible;
}

.mpick-body :deep(.project-row-main),
.mpick-body :deep(.project-row-open) {
  min-height: 44px;
}

.mpick-lock,
.mpick-only-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 12px 4px 0;
  font-size: var(--fg2-fs-sub);
  color: var(--fg2-text-3);
}

.mpick-lock svg {
  flex: none;
  width: 14px;
  height: 14px;
}
</style>
