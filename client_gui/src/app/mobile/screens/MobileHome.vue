<template>
  <div class="mhome" data-test="mobile-home">
    <MobileHeader :title="PRODUCT_NAME" />
    <div class="mhome-body">
      <p class="mhome-greeting">{{ user ? t('greeting', { name: user.username }) : t('greeting_anon') }}</p>
      <div class="mhome-cards">
        <button type="button" class="mhome-card" :disabled="openingProjects" data-card="projects" @click="openProjects">
          <span class="mhome-card-title">{{ t('projects') }}</span>
          <span class="mhome-card-desc">{{ openingProjects ? t('loading') : t('projects_desc') }}</span>
        </button>
        <button type="button" class="mhome-card" :disabled="!recentFlow" data-card="continue" @click="continueFlow">
          <span class="mhome-card-title">{{ t('continue') }}</span>
          <span class="mhome-card-desc">{{ recentFlow?.name ?? t('continue_none') }}</span>
        </button>
        <button type="button" class="mhome-card" data-card="ai" @click="ctx.showTab('more')">
          <span class="mhome-card-title">{{ t('ai') }}</span>
          <span class="mhome-card-desc">{{ t('ai_desc') }}</span>
        </button>
        <button type="button" class="mhome-card" data-card="settings" @click="ctx.showTab('more')">
          <span class="mhome-card-title">{{ t('settings') }}</span>
          <span class="mhome-card-desc">{{ t('settings_desc') }}</span>
        </button>
        <button type="button" class="mhome-card" data-card="git" @click="ctx.showTab('git')">
          <span class="mhome-card-go" aria-hidden="true">›</span>
          <span class="mhome-card-title">{{ t('git') }}</span>
          <span class="mhome-card-desc">{{ t('git_desc') }}</span>
          <span class="mhome-card-sub" :class="{ 'is-flow': openFlowName }">{{ openFlowName ?? t('git_no_flow') }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { PRODUCT_NAME } from '@shared/productName'
import { useCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import MobileHeader from '../MobileHeader.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

const t = useMobileMessages('home', {
  ko: {
    greeting: '좋은 하루입니다, {name} 님.',
    greeting_anon: '좋은 하루입니다.',
    projects: '프로젝트',
    projects_desc: '프로젝트를 골라 엽니다',
    loading: '불러오는 중...',
    continue: '이어서 하기',
    continue_none: '최근에 연 플로우가 없습니다',
    ai: '내 AI',
    ai_desc: '에이전트 · 내 AI 상태',
    settings: '내 설정',
    settings_desc: '계정 · 보안',
    git: 'Git',
    git_desc: '브랜치 · 변경 · 충돌',
    git_no_flow: '플로우를 열면 볼 수 있습니다',
  },
  en: {
    greeting: 'Have a good day, {name}.',
    greeting_anon: 'Have a good day.',
    projects: 'Projects',
    projects_desc: 'Pick a project to open',
    loading: 'Loading...',
    continue: 'Continue',
    continue_none: 'No recently opened flow',
    ai: 'My AI',
    ai_desc: 'Agents · My AI status',
    settings: 'My settings',
    settings_desc: 'Account · Security',
    git: 'Git',
    git_desc: 'Branch · Changes · Conflicts',
    git_no_flow: 'Open a flow to see it',
  },
  ja: {
    greeting: '{name} さん、よい一日を。',
    greeting_anon: 'よい一日を。',
    projects: 'プロジェクト',
    projects_desc: 'プロジェクトを選んで開きます',
    loading: '読み込み中...',
    continue: '続きから',
    continue_none: '最近開いたフローはありません',
    ai: 'マイ AI',
    ai_desc: 'エージェント · マイ AI の状態',
    settings: 'マイ設定',
    settings_desc: 'アカウント · セキュリティ',
    git: 'Git',
    git_desc: 'ブランチ · 変更 · 競合',
    git_no_flow: 'フローを開くと表示されます',
  },
})

const ctx = useMobileContext()
const projectStore = useProjectStore()
const { user } = useCurrentUser()

const recentFlow = computed(() => projectStore.recentFlows[0] ?? null)
const openFlowName = computed(() => ctx.state.flow?.flowName ?? null)

// With only one Project the picker is skipped.
const openingProjects = ref(false)
async function openProjects(): Promise<void> {
  openingProjects.value = true
  try {
    await projectStore.fetchProjects()
  } finally {
    openingProjects.value = false
  }
  const only = projectStore.error === null && projectStore.projects.length === 1 ? projectStore.projects[0] : null
  if (only) {
    projectStore.setCurrentProject(only)
    ctx.keepFlowOf(only.id)
    ctx.showHome('flows')
    return
  }
  ctx.showHome('projects')
}

function continueFlow(): void {
  const flow = recentFlow.value
  if (!flow) return
  const project = projectStore.recentProjects.find((entry) => entry.id === flow.projectId) ?? { id: flow.projectId, name: flow.projectId }
  projectStore.openRecentProject(project)
  ctx.openFlow({ projectId: flow.projectId, moduleId: flow.groupId, flowId: flow.id, flowName: flow.name })
}
</script>

<style scoped>
.mhome {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mhome-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 16px;
}

.mhome-greeting {
  margin: 4px 2px 16px;
  font-size: var(--fg2-fs-title);
  font-weight: 700;
}

.mhome-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 12px;
}

.mhome-card {
  position: relative;
  min-height: 96px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-lg);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mhome-card:disabled {
  cursor: default;
  opacity: var(--fg2-control-disabled-opacity);
}

.mhome-card:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.mhome-card-title {
  font-size: 15px;
  font-weight: 750;
}

.mhome-card-desc {
  font-size: var(--fg2-fs-sub);
  color: var(--fg2-text-2);
  overflow-wrap: anywhere;
}

.mhome-card-go {
  position: absolute;
  top: 12px;
  right: 12px;
  font-size: 14px;
  color: var(--fg2-text-3);
}

.mhome-card-sub {
  margin-top: auto;
  font-size: var(--fg2-fs-xs);
  color: var(--fg2-text-3);
  overflow-wrap: anywhere;
}

.mhome-card-sub.is-flow {
  font-weight: 600;
  color: var(--fg2-status-info-fg);
}
</style>
