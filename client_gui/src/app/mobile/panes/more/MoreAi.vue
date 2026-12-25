<template>
  <MoreScreen v-if="screen === null" :title="t('title')" :back-label="t('back')" data-test="mobile-more-ai-manage" @back="emit('back')">
    <MoreRows :rows="rows" @select="open" />
  </MoreScreen>
  <MoreScreen v-else fill :title="t(screen)" :back-label="t('up')" :data-screen="screen" @back="screen = null">
    <MoreEmbed :kind="screen" />
  </MoreScreen>
</template>

<script setup lang="ts">
// More › AI management: the list of its screens and the one opened from it. Back goes to the list, then to More.
import { computed, ref } from 'vue'
import { useMobileMessages } from '../../mobileMessages'
import MoreEmbed from './MoreEmbed.vue'
import MoreRows from './MoreRows.vue'
import MoreScreen from './MoreScreen.vue'

const emit = defineEmits<{ back: [] }>()

const SCREENS = ['policy'] as const
type Screen = (typeof SCREENS)[number]

const t = useMobileMessages('more_ai', {
  ko: { title: 'AI 관리', back: '더보기로', up: 'AI 관리로', policy: '질의 방침' },
  en: { title: 'AI Management', back: 'Back to More', up: 'Back to AI Management', policy: 'Question policy' },
  ja: { title: 'AI 管理', back: 'その他へ', up: 'AI 管理へ', policy: '質問方針' },
})

const screen = ref<Screen | null>(null)
const rows = computed(() => SCREENS.map((key) => ({ key, label: t(key) })))

function open(key: string): void {
  screen.value = SCREENS.find((item) => item === key) ?? null
}
</script>
