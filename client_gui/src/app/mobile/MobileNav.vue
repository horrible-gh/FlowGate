<template>
  <nav class="mnav" :class="`is-${layout}`" :aria-label="t('label')" data-test="mobile-nav">
    <button
      v-for="tab in MOBILE_TABS"
      :key="tab"
      type="button"
      class="mnav-tab"
      :class="{ 'is-on': tab === current }"
      :aria-current="tab === current ? 'page' : undefined"
      :aria-label="t(tab)"
      :data-tab="tab"
      @click="emit('select', tab)"
    >
      <svg class="mnav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" v-html="ICONS[tab]" />
      <span class="mnav-label">{{ t(tab) }}</span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import { MOBILE_TABS, type MobileTab } from './mobileContext'
import { useMobileMessages } from './mobileMessages'

defineProps<{ current: MobileTab; layout: 'bottom' | 'rail' }>()
const emit = defineEmits<{ select: [tab: MobileTab] }>()

const t = useMobileMessages('nav', {
  ko: { label: '메뉴', home: '홈', chat: '대화', git: 'Git', files: '파일', more: '더보기' },
  en: { label: 'Menu', home: 'Home', chat: 'Chat', git: 'Git', files: 'Files', more: 'More' },
  ja: { label: 'メニュー', home: 'ホーム', chat: '会話', git: 'Git', files: 'ファイル', more: 'その他' },
})

// Static markup only.
const ICONS: Record<MobileTab, string> = {
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M9 21v-7h6v7"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  git: '<circle cx="6" cy="5" r="2"/><circle cx="18" cy="6" r="2"/><circle cx="7" cy="19" r="2"/><path d="M6 7v5c0 2 1 4 4 4h4c3 0 4-2 4-4V8"/>',
  files: '<path d="M3 7h6l2 2h10v10H3z"/><path d="M3 7V5h7l2 2"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
}
</script>

<style scoped>
.mnav {
  display: flex;
  background: var(--fg2-panel);
  border-color: var(--fg2-line-strong);
  border-style: solid;
  border-width: 0;
}

.mnav.is-bottom {
  flex-direction: row;
  border-top-width: 1px;
  padding: 0 var(--fg2-safe-right) var(--fg2-safe-bottom) var(--fg2-safe-left);
}

.mnav.is-rail {
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  border-right-width: 1px;
  padding: var(--fg2-safe-top) 0 var(--fg2-safe-bottom) var(--fg2-safe-left);
}

.mnav-tab {
  flex: 1 1 0;
  min-width: 44px;
  min-height: 52px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 4px 2px;
  border: 0;
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: var(--fg2-fs-xs);
  cursor: pointer;
}

.mnav.is-rail .mnav-tab {
  flex: 0 0 auto;
  width: 64px;
}

.mnav-tab.is-on {
  color: var(--fg2-status-info-fg);
  font-weight: 700;
}

.mnav-tab:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.mnav-icon {
  width: 22px;
  height: 22px;
}
</style>
