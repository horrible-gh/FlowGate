<template>
  <div class="mmore" data-test="mobile-more-pane">
    <template v-if="screen === null">
      <MobileHeader :title="t('title')" />
      <div class="mmore-body">
        <ul class="mmore-list">
          <li>
            <button type="button" class="mmore-item" data-test="mobile-more-notifications" @click="screen = 'notifications'">
              <span>{{ t('notifications') }}</span><span class="mmore-chev" aria-hidden="true">›</span>
            </button>
          </li>
        </ul>
        <h2 class="mmore-group">{{ t('settings') }}</h2>
        <ul class="mmore-list">
          <li v-for="item in SETTINGS" :key="item">
            <button type="button" class="mmore-item" :data-test="`mobile-more-open-${item}`" @click="screen = item">
              <span>{{ t(item) }}</span><span class="mmore-chev" aria-hidden="true">›</span>
            </button>
          </li>
        </ul>
        <ul class="mmore-list mmore-rest">
          <li v-for="item in TOOLS" :key="item">
            <button type="button" class="mmore-item" :data-test="`mobile-more-open-${item}`" @click="screen = item">
              <span>{{ t(item) }}</span><span class="mmore-chev" aria-hidden="true">›</span>
            </button>
          </li>
          <li>
            <button type="button" class="mmore-item" data-test="mobile-view-desktop" @click="viewDesktop">
              <span>{{ t('view_desktop') }}</span>
            </button>
          </li>
          <li>
            <button type="button" class="mmore-item" data-test="mobile-more-licenses" @click="openLicenseWindow()">
              <span>{{ t('licenses') }}</span>
            </button>
          </li>
          <li>
            <button type="button" class="mmore-item is-danger" data-test="mobile-more-logout" @click="confirming = true">
              <span>{{ t('logout') }}</span>
            </button>
          </li>
        </ul>
      </div>
    </template>
    <template v-else>
      <MobileHeader :title="t(screen)" :back-label="t('back')" @back="screen = null" />
      <div class="mmore-detail" :data-screen="screen">
        <template v-if="screen === 'notifications'"><MoreNotifications v-if="active" /></template>
        <MoreEmbed v-else :kind="screen" />
      </div>
    </template>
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
// The More tab: notifications, my settings (account · display, security · sessions), agents, my AI, the question policy,
// the PC screen, the open-source licenses and the sign-out (after a confirmation). Each row opens its screen inside
// this pane with a back button; the screens are the Designer's own parts. The theme, project settings, system settings
// and the AI groups / evaluation stay on the PC (requirement 3.7-4).
import { defineAsyncComponent, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { logout } from '@/core/auth/logout'
import { useDevice } from '@/core/device'
import { openLicenseWindow } from '@/features/licenses'
import MobileHeader from '../MobileHeader.vue'
import { useMobileMessages } from '../mobileMessages'

const MoreNotifications = defineAsyncComponent(() => import('./more/MoreNotifications.vue'))
const MoreEmbed = defineAsyncComponent(() => import('./more/MoreEmbed.vue'))

const props = defineProps<{ active: boolean }>()

const SETTINGS = ['account', 'security'] as const
const TOOLS = ['agents', 'ai', 'policy'] as const
type Screen = 'notifications' | (typeof SETTINGS)[number] | (typeof TOOLS)[number]

const t = useMobileMessages('more', {
  ko: {
    title: '더보기',
    back: '더보기로',
    notifications: '알림',
    settings: '내 설정',
    account: '계정 · 화면',
    security: '보안 · 세션',
    agents: '에이전트',
    ai: '내 AI',
    policy: '질의 방침',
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
    settings: 'My settings',
    account: 'Account · display',
    security: 'Security · sessions',
    agents: 'Agents',
    ai: 'My AI',
    policy: 'Question policy',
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
    settings: 'マイ設定',
    account: 'アカウント · 画面',
    security: 'セキュリティ · セッション',
    agents: 'エージェント',
    ai: 'マイ AI',
    policy: '質問方針',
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
  display: flex;
  flex-direction: column;
}

.mmore-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}

.mmore-detail {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.mmore-list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mmore-rest {
  margin-top: 16px;
}

.mmore-group {
  margin: 16px 4px 8px;
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-sub);
  font-weight: 700;
}

/* F91-13: 36px rows, 8px apart; a transparent ::after keeps a 44px touch area without overlapping the next row. */
.mmore-item {
  position: relative;
  width: 100%;
  min-height: 36px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  text-align: left;
  cursor: pointer;
}

.mmore-item::after {
  content: '';
  position: absolute;
  inset: -5px -1px; /* 1px border: 44px high, as wide as the row */
}

.mmore-item.is-danger {
  color: var(--fg2-status-danger-fg);
}

.mmore-chev {
  color: var(--fg2-text-3);
  font-size: 20px;
}

.mmore-item:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}
</style>
