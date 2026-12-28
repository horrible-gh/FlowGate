<template>
  <!-- the Q&A ↗ windows of every document with one open (useQnaWindows), drawn by the Frame for as
       long as it lives whatever is selected: no card, another card, another tab. Each document's windows keep the
       target they were opened for; only a window's own × closes it. The app-level host (`fallback`) draws them
       only while no Frame host is mounted. -->
  <template v-if="!fallback || !qnaWindowFrames">
    <QnaWindows
      v-for="entry in qnaWindowDocuments"
      :key="entry.key"
      :target="entry.target"
      :windows="entry.windows"
      :writable="entry.writable"
      :flow="entry.flow"
      @close="(itemId: number) => closeQnaWindow(entry.key, itemId)"
    />
  </template>
</template>

<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import type { QnaTarget } from './qnaTarget'
import QnaWindows from './QnaWindows.vue'
import { closeQnaWindow, followQnaWindowTarget, qnaWindowDocuments, qnaWindowFrames } from './useQnaWindows'

const props = defineProps<{
  /** The selected target, or null (nothing selected): it only refreshes the windows of its own document. */
  target?: QnaTarget | null
  fallback?: boolean
}>()

if (!props.fallback) {
  qnaWindowFrames.value += 1
  onBeforeUnmount(() => { qnaWindowFrames.value -= 1 })
}

watch(() => props.target ?? null, (target) => followQnaWindowTarget(target), { immediate: true })
</script>
