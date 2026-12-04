<template>
  <div class="mpane" data-test="mobile-git-pane">
    <MobileHeader :title="t('title')" />
    <div class="mgit-body">
      <DesignerGitPanel v-if="flow" :project-id="flow.projectId" :flow="flowRef" :active="active" />
      <p v-else class="mpane-note" data-test="mobile-git-no-flow">{{ t('no_flow') }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
// The Git tab: the Designer's Git panel on the open Flow. `active`: the tab is shown.
import { computed } from 'vue'
import { DesignerGitPanel } from '@/features/git'
import MobileHeader from '../MobileHeader.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

defineProps<{ active: boolean }>()

const { state, flowRef } = useMobileContext()
const flow = computed(() => state.flow)

const t = useMobileMessages('git', {
  ko: { title: 'Git', no_flow: '플로우를 먼저 고르세요.', view_content: '내용 보기', card_handled_mobile: '이 충돌은 PC 화면에서 그 카드의 ‘병합 · 충돌’ 탭에서 처리합니다. 폰·태블릿에서는 처리할 수 없습니다.' },
  en: { title: 'Git', no_flow: 'Open a flow first.', view_content: 'View content', card_handled_mobile: 'This conflict is handled on the PC screen, in that card\'s \'Merge · Conflict\' tab. It cannot be handled on a phone or tablet.' },
  ja: { title: 'Git', no_flow: '先にフローを選んでください。', view_content: '内容を見る', card_handled_mobile: 'この競合は PC 画面で、そのカードの「マージ · 競合」タブで処理します。スマートフォン・タブレットでは処理できません。' },
})
</script>

<style scoped>
.mpane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mgit-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.mpane-note {
  margin: 24px 16px;
  color: var(--fg2-text-3);
  font-size: var(--fg2-fs-body);
}
</style>
