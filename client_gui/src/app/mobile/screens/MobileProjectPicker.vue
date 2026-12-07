<template>
  <div class="mpick" data-test="mobile-projects">
    <MobileHeader :title="t('title')" :back-label="t('back')" @back="ctx.showHome('home')">
      <!-- Mockup screen 3: an icon-only ＋ in the header, shown to administrators only. -->
      <IconButton
        v-if="canCreate"
        variant="ghost"
        size="lg"
        class="mpick-new"
        :label="t('new_project')"
        :title="t('new_project')"
        data-test="mobile-project-new"
        @click="createOpen = true"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false">
          <path d="M12 5v14" /><path d="M5 12h14" />
        </svg>
      </IconButton>
    </MobileHeader>
    <!-- With no Project and no right to create one there is nothing to search: only the note shows. -->
    <div v-if="!noProjectsNoRight" class="mpick-search" data-test="mobile-project-search">
      <Input v-model="query" type="search" :placeholder="t('search')" :aria-label="t('search')" autocomplete="off" />
    </div>
    <div ref="bodyEl" class="mpick-body">
      <p v-if="noProjectsNoRight" class="mpick-only-note" data-test="mobile-project-none">{{ t('none_no_right') }}</p>
      <template v-else>
        <div v-if="projectStore.loading" class="mpick-state">
          <LoadingState :label="tg('gui.project.list.loading')" />
        </div>
        <div v-else-if="projectStore.error !== null" class="mpick-state">
          <ErrorState :title="tg('gui.project.list.load_failed')" :message="projectStore.error || undefined">
            <template #action>
              <Button variant="secondary" size="sm" @click="projectStore.fetchProjects()">{{ tg('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
        </div>
        <div v-else-if="filtered.length === 0" class="mpick-state">
          <EmptyState
            v-if="projectStore.projects.length === 0"
            :title="tg('gui.project.list.empty_title')"
            :description="tg('gui.project.list.empty_description')"
          />
          <EmptyState v-else :title="tg('gui.project.list.no_match_title')" :description="tg('gui.project.list.no_match_description')" />
        </div>
        <ul v-else class="mpick-list" :aria-label="tg('gui.project.list.aria')" data-test="mobile-project-list">
          <MobileProjectRow
            v-for="project in filtered"
            :key="project.id"
            :project="project"
            :current="project.id === projectStore.currentProjectId"
            :highlighted="project.id === highlightId"
            @open="open"
          />
        </ul>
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
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import IconButton from '@/components/ui/IconButton.vue'
import Input from '@/components/ui/Input.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { ProjectCreateDialog, useProjectStore, type Project } from '@/features/project'
import MobileHeader from '../MobileHeader.vue'
import MobileProjectRow from './MobileProjectRow.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

const t = useMobileMessages('projects', {
  ko: {
    title: '프로젝트 열기',
    back: '홈으로',
    search: '프로젝트 이름, 설명 검색',
    new_project: '새 프로젝트',
    ask_admin: '새 프로젝트는 관리자에게 요청하세요.',
    none_no_right: '프로젝트가 없습니다. 관리자에게 새 프로젝트 생성을 요청하세요.',
  },
  en: {
    title: 'Open project',
    back: 'Back to home',
    search: 'Search project name or description',
    new_project: 'New project',
    ask_admin: 'Ask an administrator for a new project.',
    none_no_right: 'There are no projects. Ask an administrator to create one.',
  },
  ja: {
    title: 'プロジェクトを開く',
    back: 'ホームへ',
    search: 'プロジェクト名・説明を検索',
    new_project: '新規プロジェクト',
    ask_admin: '新しいプロジェクトは管理者に依頼してください。',
    none_no_right: 'プロジェクトがありません。管理者に新しいプロジェクトの作成を依頼してください。',
  },
})

// Loading / error / empty wording is the PC project list's own.
const { t: tg } = useI18n()
const ctx = useMobileContext()
const projectStore = useProjectStore()
const { user } = useCurrentUser()

// Creating a Project is the server's call: only an administrator (/auth/me) may, as on the PC.
const canCreate = computed(() => user.value?.isAdmin === true)
const loaded = computed(() => !projectStore.loading && projectStore.error === null)
const noProjectsNoRight = computed(() => loaded.value && !canCreate.value && projectStore.projects.length === 0)
const showLock = computed(() => loaded.value && !canCreate.value)

const query = ref('')
const createOpen = ref(false)
const bodyEl = ref<HTMLElement | null>(null)
const highlightId = ref<string | null>(null)
let highlightTimer: ReturnType<typeof setTimeout> | null = null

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

function clearHighlightTimer(): void {
  if (highlightTimer !== null) clearTimeout(highlightTimer)
  highlightTimer = null
}

// A new Project is only flashed in the list; it opens when tapped.
function onCreated(project: Project): void {
  createOpen.value = false
  query.value = ''
  highlightId.value = project.id
  clearHighlightTimer()
  highlightTimer = setTimeout(() => {
    highlightId.value = null
    highlightTimer = null
  }, 2000)
  void nextTick(() => {
    const rows = bodyEl.value?.querySelectorAll<HTMLElement>('[data-project-id]') ?? []
    Array.from(rows).find((el) => el.dataset.projectId === project.id)?.scrollIntoView({ block: 'nearest' })
  })
}

onMounted(() => {
  void projectStore.fetchProjects()
})

onBeforeUnmount(clearHighlightTimer)
</script>

<style scoped>
.mpick {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* Same 44px touch target as the header's back button; the ＋ itself is drawn at 60%.
   Scoped under .mpick so it outranks IconButton's own size/colour classes whatever the style order. */
.mpick .mpick-new {
  flex: none;
  width: 44px;
  height: 44px;
  border-radius: var(--fg2-control-radius);
  color: var(--fg2-blue);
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
  padding: 0 0 16px;
}

.mpick-state {
  padding: 0 12px;
}

.mpick-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mpick-lock,
.mpick-only-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 12px 16px 0;
  font-size: var(--fg2-fs-sub);
  color: var(--fg2-text-3);
}

.mpick-lock svg {
  flex: none;
  width: 14px;
  height: 14px;
}
</style>
