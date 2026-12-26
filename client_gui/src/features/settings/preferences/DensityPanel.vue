<template>
  <div class="start-density" data-test="start-density-panel">
    <p v-if="designerViewSettings.loading && !designerViewSettings.loaded" class="start-density-status" role="status">{{ t('gui.settings.preferences.density.loading') }}</p>
    <p v-else-if="designerViewSettings.loadFailed" class="start-density-status is-error" role="alert">
      {{ t('gui.settings.preferences.density.load_failed') }}
      <button type="button" class="start-density-link" data-test="start-density-retry" @click="loadDesignerView">{{ t('gui.settings.preferences.density.retry') }}</button>
    </p>
    <p class="start-density-intro">{{ t('gui.settings.preferences.density.intro') }}</p>
    <div class="start-density-list" role="radiogroup" :aria-label="t('gui.settings.preferences.tabs.density')">
      <label v-for="option in START_DENSITIES" :key="option" class="start-density-row" :class="{ 'is-on': startDensity.value === option }" :data-density="option" data-test="start-density-row">
        <input type="radio" class="start-density-radio" name="designer-start-density" :value="option" :checked="startDensity.value === option" data-test="start-density-radio" @change="setStartDensity(option)">
        <span class="start-density-name">
          <span class="start-density-label">{{ t(`gui.settings.preferences.density.options.${option}`) }}</span>
          <span class="start-density-help">{{ stepText(option) }}</span>
        </span>
      </label>
    </div>
    <p v-if="designerViewSettings.saveFailed" class="start-density-status is-error" role="alert" data-test="start-density-save-failed">{{ t('gui.settings.preferences.density.save_failed') }}</p>
    <p class="start-density-foot">{{ t('gui.settings.preferences.density.current_note') }}</p>
  </div>
</template>

<script setup lang="ts">
// Layout density tab: one of Wide / Normal / Narrow / Autonomous — the density the Designer starts in when it opens (the
// View menu's density, which is only the current screen's, is not saved). The choice is saved to the account at once
// (designerViewSettings.ts); there is no save button, and an open Designer keeps the density it has until it is reopened.
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { DENSITY_MOVE_STEP, densityFromStart } from '@/features/designer/top/designerTop'
import { START_DENSITIES, designerViewSettings, loadDesignerView, setStartDensity, startDensity, type StartDensity } from '@/core/display/designerViewSettings'

const { t } = useI18n()

/** What the density does to a dragged card — the Canvas's own step table, not a second copy of the numbers. */
function stepText(option: StartDensity): string {
  const step = DENSITY_MOVE_STEP[densityFromStart(option)]
  return step === null ? String(t('gui.settings.preferences.density.step_none')) : String(t('gui.settings.preferences.density.step', { step }))
}

// The window reads the saved value each time it opens, so a change made on another PC shows here.
onMounted(() => { void loadDesignerView() })
</script>

<style scoped>
.start-density { display: flex; flex-direction: column; gap: 8px; }
.start-density-intro { margin: 0; color: var(--fg2-muted); font-size: 11px; line-height: 1.5; }
.start-density-list { display: flex; flex-direction: column; gap: 4px; }
.start-density-row { display: flex; align-items: center; gap: 10px; padding: 7px 8px; border: 1px solid var(--fg2-line); border-radius: var(--fg2-theme-r, 6px); cursor: pointer; }
.start-density-row:hover { border-color: var(--fg2-line-strong); }
.start-density-row.is-on { border-color: var(--fg2-blue, #4ba3ff); background: var(--fg2-selected, color-mix(in srgb, var(--fg2-blue, #4ba3ff) 12%, var(--fg2-panel))); }
.start-density-radio { margin: 0; cursor: pointer; }
.start-density-radio:focus-visible, .start-density-link:focus-visible { outline: 2px solid var(--fg2-focus, #7cc0ff); outline-offset: 1px; }
.start-density-name { display: flex; flex-direction: column; min-width: 0; }
.start-density-label { font-weight: 700; color: var(--fg2-text); }
.start-density-help { font-size: var(--fg2-theme-fs-xs, 10.5px); color: var(--fg2-muted); }
.start-density-foot { margin: 4px 0 0; color: var(--fg2-muted); font-size: 11px; line-height: 1.5; }
.start-density-status { margin: 0; color: var(--fg2-muted); }
.start-density-status.is-error { color: var(--fg2-theme-danger, var(--fg2-danger, #e5484d)); }
.start-density-link { padding: 0; border: 0; background: none; color: var(--fg2-blue, #4ba3ff); font: inherit; text-decoration: underline; cursor: pointer; }
</style>
