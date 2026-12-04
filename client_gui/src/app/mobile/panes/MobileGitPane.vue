<template>
  <div class="mpane" data-test="mobile-git-pane">
    <MobileHeader :title="t('title')" />
    <p class="mpane-note">{{ t('soon') }}</p>
  </div>
</template>

<script setup lang="ts">
// Placeholder of the Git tab; its content comes with its own card. `active`: the tab is shown.
import MobileHeader from '../MobileHeader.vue'
import { useMobileMessages } from '../mobileMessages'

defineProps<{ active: boolean }>()

const t = useMobileMessages('git', {
  ko: { title: 'Git', soon: '준비 중' },
  en: { title: 'Git', soon: 'Coming soon' },
  ja: { title: 'Git', soon: '準備中' },
})
</script>

<style scoped>
.mpane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mpane-note {
  margin: 24px 16px;
  color: var(--fg2-text-3);
  font-size: var(--fg2-fs-body);
}
</style>
