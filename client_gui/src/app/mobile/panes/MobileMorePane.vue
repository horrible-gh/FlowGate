<template>
  <div class="mmore" data-test="mobile-more-pane">
    <MoreScreen v-if="screen === null" :title="t('title')">
      <MoreRows v-for="(group, index) in groups" :key="index" :rows="group" @select="press" />
    </MoreScreen>
    <MoreProject v-else-if="screen === 'project'" @back="screen = null" />
    <MoreAi v-else-if="screen === 'ai_manage'" @back="screen = null" />
    <MoreSettings v-else-if="screen === 'settings'" @back="screen = null" @tools="toolLogins = true" />
    <MoreScreen v-else fill :title="t(screen)" :back-label="t('back')" :data-screen="screen" @back="leaveScreen">
      <template v-if="screen === 'notifications'"><MoreNotifications v-if="active" /></template>
      <MoreEmbed v-else :kind="screen" />
    </MoreScreen>
    <ToolLoginWindows v-if="toolLogins" />
    <ConfirmDialog
      :open="confirming"
      :title="t('logout_title')"
      :message="t('logout_message')"
      danger
      icon="logout"
      :busy="signingOut"
      :confirm-label="t('logout')"
      :cancel-label="t('cancel')"
      @confirm="signOut"
      @cancel="confirming = false"
    />
  </div>
</template>

<script setup lang="ts">
// The More tab: notifications; the projects, AI management and settings, each a screen with its own inner screens
// (more/MoreProject.vue, MoreAi.vue, MoreSettings.vue); the theme, my AI and agents, opened directly; the PC screen, the
// open-source licenses and the sign-out (after a confirmation). Each row opens its screen inside this pane with a back
// button; the screens are the Designer's own parts.
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { logout } from '@/core/auth/logout'
import { useDevice } from '@/core/device'
import { askPane, paneHolds, providePane } from '@/core/overlay/panes'
import { openLicenseWindow } from '@/features/licenses'
import { useMobileMessages } from '../mobileMessages'
import MoreRows, { type MoreRow } from './more/MoreRows.vue'
import MoreScreen from './more/MoreScreen.vue'

const MoreNotifications = defineAsyncComponent(() => import('./more/MoreNotifications.vue'))
const MoreEmbed = defineAsyncComponent(() => import('./more/MoreEmbed.vue'))
const MoreProject = defineAsyncComponent(() => import('./more/MoreProject.vue'))
const MoreAi = defineAsyncComponent(() => import('./more/MoreAi.vue'))
const MoreSettings = defineAsyncComponent(() => import('./more/MoreSettings.vue'))
const ToolLoginWindows = defineAsyncComponent(() => import('@/features/settings/ToolLoginWindows.vue'))

const props = defineProps<{ active: boolean }>()

// A screen here with unsaved edits (the agents) holds this pane: the way back and a move to another tab ask its own
// question first (features/settings/components/useUnsavedLeaveGuard.ts).
const MORE_PANE = 'mobile-more'
providePane(MORE_PANE)

const SCREENS = ['notifications', 'project', 'ai_manage', 'settings', 'theme', 'ai', 'agents'] as const
type Screen = (typeof SCREENS)[number]

const t = useMobileMessages('more', {
  ko: {
    title: '더보기',
    back: '더보기로',
    notifications: '알림',
    project: '프로젝트',
    ai_manage: 'AI 관리',
    settings: '설정',
    theme: '테마',
    ai: '내 AI',
    agents: '에이전트',
    view_desktop: 'PC 화면으로 보기',
    licenses: '오픈소스 라이선스',
    logout: '로그아웃',
    logout_title: '로그아웃할까요?',
    logout_message: '이 기기에서 로그아웃합니다.',
    cancel: '취소',
  },
  en: {
    title: 'More',
    back: 'Back to More',
    notifications: 'Notifications',
    project: 'Projects',
    ai_manage: 'AI Management',
    settings: 'Settings',
    theme: 'Theme',
    ai: 'My AI',
    agents: 'Agents',
    view_desktop: 'View PC screen',
    licenses: 'Open-source licenses',
    logout: 'Sign out',
    logout_title: 'Sign out?',
    logout_message: 'You will be signed out on this device.',
    cancel: 'Cancel',
  },
  ja: {
    title: 'その他',
    back: 'その他へ',
    notifications: '通知',
    project: 'プロジェクト',
    ai_manage: 'AI 管理',
    settings: '設定',
    theme: 'テーマ',
    ai: 'マイ AI',
    agents: 'エージェント',
    view_desktop: 'PC 画面で表示',
    licenses: 'オープンソースライセンス',
    logout: 'ログアウト',
    logout_title: 'ログアウトしますか？',
    logout_message: 'この端末からログアウトします。',
    cancel: 'キャンセル',
  },
})

const device = useDevice()
const router = useRouter()

const screen = ref<Screen | null>(null)
const confirming = ref(false)
const signingOut = ref(false)
/** The login windows of the tool installation, from the first time that screen is opened: a login outlives the screen. */
const toolLogins = ref(false)

const opens = (key: Screen, test?: string): MoreRow => ({ key, label: t(key), test })
const groups = computed<MoreRow[][]>(() => [
  [opens('notifications', 'mobile-more-notifications')],
  [opens('project'), opens('ai_manage'), opens('settings')],
  [opens('theme'), opens('ai'), opens('agents')],
  [
    { key: 'view_desktop', label: t('view_desktop'), action: true, test: 'mobile-view-desktop' },
    { key: 'licenses', label: t('licenses'), action: true, test: 'mobile-more-licenses' },
    { key: 'logout', label: t('logout'), action: true, danger: true, test: 'mobile-more-logout' },
  ],
])

function press(key: string): void {
  if (key === 'view_desktop') viewDesktop()
  else if (key === 'licenses') openLicenseWindow()
  else if (key === 'logout') confirming.value = true
  else screen.value = SCREENS.find((item) => item === key) ?? null
}

const holds = () => paneHolds(MORE_PANE)

/** Ask about the unsaved edits; when they may go, the screen that had them is closed. */
async function release(): Promise<boolean> {
  if (!(await askPane(MORE_PANE))) return false
  screen.value = null
  return true
}
defineExpose({ holds, release })

function leaveScreen(): void {
  if (holds()) void release()
  else screen.value = null
}

// A confirmation left open closes when the tab is left; the notifications stop reading while the tab is not shown.
watch(
  () => props.active,
  (active) => {
    if (!active) confirming.value = false
  },
)

// Requirement 3.1-6: "PC 화면으로 보기" opens the Designer at once, not the PC screen of whatever route the mobile frame
// sat on (its home is `/`, the PC Dashboard). The choice is stored first, so the router's mobile guard lets the
// Designer route through; the Designer then shows the Project the mobile frame had open.
function viewDesktop(): void {
  device.setView('desktop')
  void router.push('/designer').catch(() => undefined)
}

async function signOut(): Promise<void> {
  if (signingOut.value) return
  signingOut.value = true
  try {
    await logout()
  } finally {
    signingOut.value = false
    confirming.value = false
  }
}
</script>

<style scoped>
.mmore {
  height: 100%;
  min-height: 0;
}
</style>
