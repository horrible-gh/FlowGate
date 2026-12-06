<template>
  <!-- F91-18: a Flow's "chat AI responding" mark (the right dock's '대화' bubble at 14px), shared by the Flow tab and the project tree. -->
  <span class="flow-chat-mark" role="img" :aria-label="label" :title="tooltip ? label : undefined"><ChatBubbleIcon :size="14" /></span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import ChatBubbleIcon from '../ui/ChatBubbleIcon.vue'

withDefaults(defineProps<{ tooltip?: boolean }>(), { tooltip: true })

const { t } = useI18n()
const label = computed(() => t('gui.designer.center.tab_chat'))
</script>

<style scoped>
.flow-chat-mark {
  position: relative;
  display: inline-flex;
  width: 14px;
  height: 14px;
  vertical-align: -3px;
}

.flow-chat-mark :deep(svg) {
  display: block;
}
</style>
