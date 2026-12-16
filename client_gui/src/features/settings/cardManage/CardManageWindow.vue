<template>
  <ModelessShell ref="shell" kind-color="#f0a23a" :open="cardManageWindowUi.open" :minimized="cardManageWindowUi.minimized" :title="title"
    :initial-x="48" :initial-y="initialY" :initial-width="initialWidth" :initial-height="initialHeight" :min-width="360" :min-height="300"
    @update:minimized="cardManageWindowUi.minimized = $event" @close="closeCardManageWindow">
    <div class="card-manage-window" data-test="card-manage-window" :data-tab="cardManageWindowUi.tab">
      <Tabs :tabs="tabs" :model-value="cardManageWindowUi.tab" :aria-label="t('gui.taskbar.group_cards')" class="card-manage-tabs" data-test="card-manage-tabs" @update:model-value="selectTab" />
      <CardRunPanel v-if="cardManageWindowUi.tab === 'run'" :flow-id="flowId" in-window />
      <CardCountPanel v-else :flow-id="flowId" />
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
// 「내 카드 관리」 as a Designer window: 「실행 시간」 (CardRunPanel, the same component the settings page /settings/me/card-run shows)
// and 「횟수」 (CardCountPanel). Open / close state and the tab are cardManageWindow.ts's.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Tabs, { type TabItem } from '@/components/ui/Tabs.vue'
import CardCountPanel from './CardCountPanel.vue'
import CardRunPanel from './CardRunPanel.vue'
import { cardManageWindowUi, closeCardManageWindow } from './cardManageWindow'
// flowId: the Flow open in the Designer, for 「지금 열린 Flow만」.
defineProps<{ flowId?: string | null }>()
const { t } = useI18n()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const tabs = computed<TabItem[]>(() => [
  { key: 'run', label: t('gui.taskbar.card_run') },
  { key: 'counts', label: t('gui.taskbar.card_counts') },
])
const title = computed(() => t('gui.taskbar.group_cards'))
function selectTab(tab: string): void {
  cardManageWindowUi.tab = tab === 'counts' ? 'counts' : 'run'
}
// Wide enough for the 「기존 카드에 적용」 table with two time columns.
const initialWidth = Math.min(640, Math.max(360, window.innerWidth - 96))
// Fits the longer tab (「횟수」: tabs, five rows and the foot) with nothing left empty below.
const initialHeight = Math.min(510, Math.max(300, window.innerHeight - 200))
// Opens above the taskbar, clear of the menu board's place.
const initialY = Math.max(70, window.innerHeight - initialHeight - 90)
// Asked for again while open (taskbar card, card settings): the window comes to the front.
watch(() => cardManageWindowUi.raise, () => shell.value?.bringToFront())
// The window belongs to the Designer that mounts it: leaving the Designer closes it.
onBeforeUnmount(closeCardManageWindow)
</script>
<style scoped>
.card-manage-window { height: 100%; min-height: 0; overflow: auto; padding: 4px 2px; font-size: 13px; }
.card-manage-tabs { margin-bottom: 10px; }
</style>
