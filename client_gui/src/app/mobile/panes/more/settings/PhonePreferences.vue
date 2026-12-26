<template>
  <div class="pwin" data-test="phone-preferences">
    <Tabs :tabs="tabs" :model-value="tab" :aria-label="t('gui.settings.preferences.tabs_label')" class="pwin-tabs" @update:model-value="tab = $event as PreferencesTab" />
    <template v-if="tab === 'font'">
      <FontScalePanel />
      <Button variant="secondary" :disabled="allDefault" data-test="preferences-font-reset-all" @click="resetAllFontScale">{{ t('gui.settings.preferences.reset_all') }}</Button>
    </template>
    <TabVisibilityPanel v-else-if="tab === 'tabs'" />
    <DensityPanel v-else />
  </div>
</template>

<script setup lang="ts">
// 「환경설정」 on the phone: the tabs and the panels of its PC window (preferences/PreferencesWindow.vue), without the window.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import Tabs, { type TabItem } from '@/components/ui/Tabs.vue'
import { FONT_SCALE_AREAS, FONT_SCALE_DEFAULT, fontScale } from '@/core/display/fontScale'
import { resetAllFontScale } from '@/core/display/fontScaleSettings'
import DensityPanel from '@/features/settings/preferences/DensityPanel.vue'
import FontScalePanel from '@/features/settings/preferences/FontScalePanel.vue'
import TabVisibilityPanel from '@/features/settings/preferences/TabVisibilityPanel.vue'
import { PREFERENCES_TABS, type PreferencesTab } from '@/features/settings/preferences/preferencesWindow'

const { t } = useI18n()
const tab = ref<PreferencesTab>('font')
const tabs = computed<TabItem[]>(() => PREFERENCES_TABS.map((key) => ({ key, label: t(`gui.settings.preferences.tabs.${key}`) })))
const allDefault = computed(() => FONT_SCALE_AREAS.every((area) => fontScale[area] === FONT_SCALE_DEFAULT))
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
