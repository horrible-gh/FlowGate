<template>
  <ModelessShell ref="shell" kind="settings" kind-color="#94a3b8" :open="preferencesWindowUi.open" :minimized="preferencesWindowUi.minimized"
    :title="t('gui.settings.preferences.title')" :initial-x="initialX" :initial-y="initialY" :initial-width="initialWidth" :initial-height="initialHeight"
    :min-width="360" :min-height="260" @update:minimized="preferencesWindowUi.minimized = $event" @close="closePreferencesWindow">
    <div class="pref-window" data-test="preferences-window">
      <div class="pref-main">
        <div ref="tabList" class="pref-tabs" role="tablist" aria-orientation="vertical" :aria-label="t('gui.settings.preferences.tabs_label')" @keydown="tabKey">
          <button v-for="tab in PREFERENCES_TABS" :id="`preferences-tab-${tab}`" :key="tab" type="button" role="tab" class="pref-tab"
            :class="{ 'is-active': preferencesWindowUi.tab === tab }" :aria-selected="preferencesWindowUi.tab === tab"
            :aria-controls="`preferences-pane-${tab}`" :tabindex="preferencesWindowUi.tab === tab ? 0 : -1" :data-tab="tab"
            data-test="preferences-tab" @click="preferencesWindowUi.tab = tab">{{ t(`gui.settings.preferences.tabs.${tab}`) }}</button>
        </div>
        <div :id="`preferences-pane-${preferencesWindowUi.tab}`" class="pref-pane" role="tabpanel"
          :aria-labelledby="`preferences-tab-${preferencesWindowUi.tab}`" :data-test="`preferences-pane-${preferencesWindowUi.tab}`">
          <FontScalePanel v-if="preferencesWindowUi.tab === 'font'" />
          <TabVisibilityPanel v-else-if="preferencesWindowUi.tab === 'tabs'" />
          <DensityPanel v-else-if="preferencesWindowUi.tab === 'density'" />
        </div>
      </div>
      <div class="pref-foot">
        <span class="pref-note">{{ t('gui.settings.preferences.note') }}</span>
        <button v-if="preferencesWindowUi.tab === 'font'" type="button" class="pref-button" data-test="preferences-font-reset-all" :disabled="allDefault" @click="resetAllFontScale">{{ t('gui.settings.preferences.reset_all') }}</button>
        <button type="button" class="pref-button" data-test="preferences-close" @click="closePreferencesWindow">{{ t('gui.settings.preferences.close') }}</button>
      </div>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
// 환경설정 (F160-3): a modeless window — moved by its title bar, the screen behind stays usable — with three tabs:
// 글꼴 크기 / 탭 보이기 (F160-4) / 배치 밀도 (F160-4). [글꼴 모두 원래대로] belongs to the 글꼴 크기 tab, so only that tab shows it.
// Open / close state is preferencesWindow.ts's, so every place that opens it reaches this one window.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { FONT_SCALE_AREAS, FONT_SCALE_DEFAULT, fontScale } from '@/core/display/fontScale'
import DensityPanel from './DensityPanel.vue'
import FontScalePanel from './FontScalePanel.vue'
import TabVisibilityPanel from './TabVisibilityPanel.vue'
import { resetAllFontScale } from './fontScaleSettings'
import { PREFERENCES_TABS, closePreferencesWindow, preferencesWindowUi } from './preferencesWindow'

const { t } = useI18n()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const tabList = ref<HTMLElement | null>(null)

// Opens over the Canvas column, clear of the left Dock, at a width the six rows read well in.
const initialWidth = Math.min(600, Math.max(360, window.innerWidth - 48))
const initialHeight = Math.min(430, Math.max(260, window.innerHeight - 160))
const initialX = Math.max(24, Math.min(300, window.innerWidth - initialWidth - 24))
const initialY = Math.max(24, Math.min(120, window.innerHeight - initialHeight - 80))

const allDefault = computed(() => FONT_SCALE_AREAS.every((area) => fontScale[area] === FONT_SCALE_DEFAULT))

// Asked for again while open (File menu, taskbar card): the window comes to the front.
watch(() => preferencesWindowUi.raise, () => shell.value?.bringToFront())
// The window belongs to the Designer that mounts it: leaving the Designer closes it, so it does not reopen by itself.
onBeforeUnmount(closePreferencesWindow)

// One tab list: ↑ ↓ (and ← →) move to the next tab, Home / End to the ends.
function tabKey(event: KeyboardEvent) {
  const index = PREFERENCES_TABS.indexOf(preferencesWindowUi.tab)
  const last = PREFERENCES_TABS.length - 1
  let next: number
  if (event.key === 'ArrowDown' || event.key === 'ArrowRight') next = index === last ? 0 : index + 1
  else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') next = index === 0 ? last : index - 1
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = last
  else return
  event.preventDefault()
  preferencesWindowUi.tab = PREFERENCES_TABS[next]
  void nextTick(() => tabList.value?.querySelector<HTMLButtonElement>(`[data-tab="${PREFERENCES_TABS[next]}"]`)?.focus())
}
</script>

<style scoped>
.pref-window { display: flex; flex-direction: column; gap: 10px; height: 100%; min-height: 0; color: var(--fg2-text); font-size: 12px; }
.pref-main { display: flex; gap: 12px; flex: 1; min-height: 0; }
.pref-tabs { display: flex; flex-direction: column; gap: 4px; flex: none; width: 118px; }
.pref-tab { padding: 7px 10px; border: 1px solid var(--fg2-line); border-radius: 6px; background: transparent; color: var(--fg2-muted); font: inherit; text-align: left; cursor: pointer; }
.pref-tab:hover { border-color: var(--fg2-line-strong); color: var(--fg2-text); }
.pref-tab.is-active { border-color: var(--fg2-blue, #4ba3ff); background: color-mix(in srgb, var(--fg2-blue, #4ba3ff) 14%, var(--fg2-panel)); color: var(--fg2-text); font-weight: 650; }
.pref-tab:focus-visible { outline: 2px solid var(--fg2-focus, #7cc0ff); outline-offset: 1px; }
.pref-pane { flex: 1; min-width: 0; min-height: 0; overflow: auto; }
.pref-foot { display: flex; align-items: center; gap: 8px; flex: none; padding-top: 8px; border-top: 1px solid var(--fg2-line); }
.pref-note { flex: 1; min-width: 0; color: var(--fg2-muted); font-size: 11px; }
.pref-button { padding: 5px 12px; border: 1px solid var(--fg2-line-strong); border-radius: 6px; background: var(--fg2-panel); color: var(--fg2-text); font: inherit; cursor: pointer; white-space: nowrap; }
.pref-button:hover:not(:disabled) { border-color: var(--fg2-blue, #4ba3ff); }
.pref-button:disabled { opacity: 0.5; cursor: default; }
.pref-button:focus-visible { outline: 2px solid var(--fg2-focus, #7cc0ff); outline-offset: 1px; }
</style>
