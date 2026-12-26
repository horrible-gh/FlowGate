<template>
  <div class="tab-visibility" data-test="tab-visibility-panel">
    <p v-if="designerViewSettings.loading && !designerViewSettings.loaded" class="tab-visibility-status" role="status">{{ t('gui.settings.preferences.visibility.loading') }}</p>
    <p v-else-if="designerViewSettings.loadFailed" class="tab-visibility-status is-error" role="alert">
      {{ t('gui.settings.preferences.visibility.load_failed') }}
      <button type="button" class="tab-visibility-link" data-test="tab-visibility-retry" @click="loadDesignerView">{{ t('gui.settings.preferences.visibility.retry') }}</button>
    </p>
    <p class="tab-visibility-intro">{{ t('gui.settings.preferences.visibility.intro') }}</p>
    <fieldset v-for="panel in PANELS" :key="panel.key" class="tab-visibility-group" :data-panel="panel.key" data-test="tab-visibility-group">
      <legend class="tab-visibility-legend">{{ t(`gui.settings.preferences.visibility.${panel.key}`) }}</legend>
      <label v-for="tab in panel.tabs" :key="tab" class="tab-visibility-row" :data-tab="tab" data-test="tab-visibility-row">
        <input type="checkbox" class="tab-visibility-check" :checked="!hiddenTabs[tab]" data-test="tab-visibility-checkbox" @change="onChange(tab, $event)">
        <span class="tab-visibility-name">{{ t(`gui.settings.preferences.visibility.names.${tab}`) }}</span>
      </label>
      <p v-if="panel.tabs.every((tab) => hiddenTabs[tab])" class="tab-visibility-folded" role="status" data-test="tab-visibility-folded">{{ t('gui.settings.preferences.visibility.folded') }}</p>
    </fieldset>
    <p v-if="designerViewSettings.saveFailed" class="tab-visibility-status is-error" role="alert" data-test="tab-visibility-save-failed">{{ t('gui.settings.preferences.visibility.save_failed') }}</p>
  </div>
</template>

<script setup lang="ts">
// Show tab tab: a checkbox per Designer tab — Project explorer (the left panel) and Palette · Conversation · Git
// (the right panel). A checked box shows the tab. Clicking changes the real screen at once and is saved to the account
// (designerViewSettings.ts); there is no save button. A panel whose tabs are all off is folded by the Designer.
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { designerViewSettings, hiddenTabs, loadDesignerView, setTabHidden, type DesignerTabKey } from '@/core/display/designerViewSettings'

const { t } = useI18n()

const PANELS: readonly { key: 'left' | 'right'; tabs: readonly DesignerTabKey[] }[] = [
  { key: 'left', tabs: ['project'] },
  { key: 'right', tabs: ['palette', 'conversation', 'git'] },
]

function onChange(tab: DesignerTabKey, event: Event) {
  setTabHidden(tab, !(event.target as HTMLInputElement).checked)
}

// The window reads the saved values each time it opens, so a change made on another PC shows here.
onMounted(() => { void loadDesignerView() })
</script>

<style scoped>
.tab-visibility { display: flex; flex-direction: column; gap: 8px; }
.tab-visibility-intro { margin: 0; color: var(--fg2-muted); font-size: 11px; line-height: 1.5; }
.tab-visibility-group { display: flex; flex-direction: column; gap: 2px; margin: 0; padding: 6px 8px 8px; border: 1px solid var(--fg2-line); border-radius: var(--fg2-theme-r, 6px); min-width: 0; }
.tab-visibility-legend { padding: 0 4px; font-weight: 700; color: var(--fg2-text); }
.tab-visibility-row { display: flex; align-items: center; gap: 8px; padding: 5px 4px; border-radius: var(--fg2-theme-r, 5px); cursor: pointer; }
.tab-visibility-row:hover { background: color-mix(in srgb, var(--fg2-text) 4%, transparent); }
.tab-visibility-check { margin: 0; cursor: pointer; }
.tab-visibility-check:focus-visible, .tab-visibility-link:focus-visible { outline: 2px solid var(--fg2-focus, #7cc0ff); outline-offset: 1px; }
.tab-visibility-name { color: var(--fg2-text); }
.tab-visibility-folded { margin: 2px 4px 0; color: var(--fg2-muted); font-size: 11px; }
.tab-visibility-status { margin: 0; color: var(--fg2-muted); }
.tab-visibility-status.is-error { color: var(--fg2-theme-danger, var(--fg2-danger, #e5484d)); }
.tab-visibility-link { padding: 0; border: 0; background: none; color: var(--fg2-blue, #4ba3ff); font: inherit; text-decoration: underline; cursor: pointer; }
</style>
