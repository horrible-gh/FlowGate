<template>
  <FloatingTip :open="open" :anchor="anchor" :id="id" data-test="ai-unavailable-tip">
    <span class="ai-tip-line" data-test="ai-unavailable-tip-cause"><strong class="ai-tip-label">{{ label }}</strong><template v-if="reason"> · {{ reason }}</template></span>
    <span v-if="reason" class="ai-tip-line ai-tip-more" data-test="ai-unavailable-tip-more">{{ t('gui.designer.center.ai_unavailable_tip_more') }}</span>
  </FloatingTip>
</template>

<script setup lang="ts">
// flowgate.v02test.F138 v3 (C4/C5/C9): the AI Unavailable badge's bubble — the Canvas card head icon and the Inspector state
// pill. Line 1 "AI Unavailable · <cause>" (the label red and bold), line 2 in grey where the cause is seen. A card whose
// cause is not told (`reason` null: an older record) shows "AI 사용 불가" alone.
import { useI18n } from 'vue-i18n'
import FloatingTip from '@/components/ui/FloatingTip.vue'

defineProps<{ open: boolean; anchor: HTMLElement | null; label: string; reason: string | null; id?: string }>()

const { t } = useI18n()
</script>

<style scoped>
.ai-tip-line { display: block; }
.ai-tip-label { color: var(--fg2-status-danger-fg, #fca5a5); font-weight: 700; }
.ai-tip-more { color: var(--fg2-muted, #8ea0bd); }
</style>
