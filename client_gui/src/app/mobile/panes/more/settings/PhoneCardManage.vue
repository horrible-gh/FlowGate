<template>
  <div class="pwin" data-test="phone-card-manage">
    <Tabs :tabs="tabs" :model-value="tab" :aria-label="t('gui.taskbar.group_cards')" class="pwin-tabs" @update:model-value="tab = $event as CardManageTab" />
    <CardDefaultsPanel :tab="tab" />
  </div>
</template>

<script setup lang="ts">
// 「내 카드 관리」 on the phone: the tabs and the content of its PC window (cardManage/CardManageWindow.vue), without the window.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Tabs, { type TabItem } from '@/components/ui/Tabs.vue'
import CardDefaultsPanel from '@/features/settings/cardManage/CardDefaultsPanel.vue'
import type { CardManageTab } from '@/features/settings/cardManage/cardManageWindow'

const TAB_KEYS: readonly CardManageTab[] = ['basic', 'work', 'test']

const { t } = useI18n()
const tab = ref<CardManageTab>('basic')
const tabs = computed<TabItem[]>(() => TAB_KEYS.map((key) => ({ key, label: t(`gui.taskbar.card_${key}`) })))
</script>

<style scoped>
.pwin {
  height: 100%;
  box-sizing: border-box;
  overflow: auto;
  padding: 12px;
  color: var(--fg2-text);
  font-size: 13px;
}

.pwin-tabs {
  margin-bottom: 10px;
}
</style>
