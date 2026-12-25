<template>
  <MoreScreen v-if="screen === null" :title="t('title')" :back-label="t('back')" data-test="mobile-more-settings" @back="emit('back')">
    <MoreRows :rows="rows" @select="open" />
  </MoreScreen>
  <MoreScreen v-else fill :title="t(screen)" :back-label="t('up')" :data-screen="screen" @back="screen = null">
    <MoreEmbed :kind="screen" />
  </MoreScreen>
</template>

<script setup lang="ts">
// More › Settings: the list of settings screens and the one opened from it. Back goes to the list, then to More.
import { computed, ref } from 'vue'
import { useMobileMessages } from '../../mobileMessages'
import MoreEmbed from './MoreEmbed.vue'
import MoreRows from './MoreRows.vue'
import MoreScreen from './MoreScreen.vue'

const emit = defineEmits<{ back: [] }>()

const SCREENS = ['account', 'security'] as const
type Screen = (typeof SCREENS)[number]

const t = useMobileMessages('more_settings', {
  ko: { title: '설정', back: '더보기로', up: '설정으로', account: '계정 · 화면', security: '보안 · 세션' },
  en: { title: 'Settings', back: 'Back to More', up: 'Back to Settings', account: 'Account · display', security: 'Security · sessions' },
  ja: { title: '設定', back: 'その他へ', up: '設定へ', account: 'アカウント · 画面', security: 'セキュリティ · セッション' },
})

const screen = ref<Screen | null>(null)
const rows = computed(() => SCREENS.map((key) => ({ key, label: t(key) })))

function open(key: string): void {
  screen.value = SCREENS.find((item) => item === key) ?? null
}
</script>
