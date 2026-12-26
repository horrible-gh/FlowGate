<template>
  <div class="font-scale" data-test="font-scale-panel">
    <p v-if="fontScaleSettings.loading && !fontScaleSettings.loaded" class="font-scale-status" role="status">{{ t('gui.settings.preferences.font.loading') }}</p>
    <p v-else-if="fontScaleSettings.loadFailed" class="font-scale-status is-error" role="alert">
      {{ t('gui.settings.preferences.font.load_failed') }}
      <button type="button" class="font-scale-link" data-test="font-scale-retry" @click="loadFontScale">{{ t('gui.settings.preferences.font.retry') }}</button>
    </p>
    <div v-for="area in FONT_SCALE_AREAS" :key="area" class="font-scale-row" :class="{ 'is-all': area === 'all' }" :data-area="area" data-test="font-scale-row">
      <span class="font-scale-name">
        <span :id="`font-scale-name-${area}`" class="font-scale-label">{{ t(`gui.settings.preferences.font.areas.${area}`) }}</span>
        <span class="font-scale-help">{{ t(`gui.settings.preferences.font.help.${area}`) }}</span>
      </span>
      <span class="font-scale-stepper" role="group" :aria-labelledby="`font-scale-name-${area}`">
        <button type="button" class="font-scale-step" data-test="font-scale-decrease" :disabled="fontScale[area] === FONT_SCALE_STEPS[0]"
          :aria-label="t('gui.settings.preferences.font.decrease', { area: areaName(area) })" @click="step(area, -1)">−</button>
        <output class="font-scale-value" data-test="font-scale-value" aria-live="polite">{{ t('gui.settings.preferences.font.value', { value: fontScale[area] }) }}</output>
        <button type="button" class="font-scale-step" data-test="font-scale-increase" :disabled="fontScale[area] === FONT_SCALE_STEPS[FONT_SCALE_STEPS.length - 1]"
          :aria-label="t('gui.settings.preferences.font.increase', { area: areaName(area) })" @click="step(area, 1)">＋</button>
      </span>
      <span class="font-scale-px" data-test="font-scale-px">{{ t('gui.settings.preferences.font.approx', { px: approximatePx(area) }) }}</span>
      <button type="button" class="font-scale-reset" data-test="font-scale-reset" :disabled="fontScale[area] === FONT_SCALE_DEFAULT"
        :aria-label="t('gui.settings.preferences.font.reset_label', { area: areaName(area) })" @click="resetFontScale(area)">{{ t('gui.settings.preferences.font.reset') }}</button>
    </div>
    <p v-if="fontScaleSettings.saveFailed" class="font-scale-status is-error" role="alert" data-test="font-scale-save-failed">{{ t('gui.settings.preferences.font.save_failed') }}</p>
    <p class="font-scale-foot">{{ t('gui.settings.preferences.font.steps_note', { steps: FONT_SCALE_STEPS.join(' · ') }) }}<br>{{ t('gui.settings.preferences.font.snippet_note') }}</p>
  </div>
</template>

<script setup lang="ts">
// Font size tab: six rows — All / Conversation / Document / Panel / Code / Terminal — each a − value ＋ stepper over the closed
// steps, the size it gives now (「approximately Npx」: base × All × the row) and [Reset] (100%). A click changes the real screen
// at once and is saved to the account (fontScaleSettings.ts); there is no save button.
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  FONT_SCALE_AREAS,
  FONT_SCALE_DEFAULT,
  FONT_SCALE_STEPS,
  approximatePx,
  fontScale,
  stepFontScale,
  type FontScaleArea,
} from '@/core/display/fontScale'
import { fontScaleSettings, loadFontScale, resetFontScale, setFontScale } from '@/core/display/fontScaleSettings'

const { t } = useI18n()

function areaName(area: FontScaleArea): string {
  return String(t(`gui.settings.preferences.font.areas.${area}`))
}

function step(area: FontScaleArea, direction: -1 | 1) {
  setFontScale(area, stepFontScale(fontScale[area], direction))
}

// The window reads the saved values each time it opens, so a change made on another PC shows here.
onMounted(() => { void loadFontScale() })
</script>

<style scoped>
.font-scale { display: flex; flex-direction: column; container-type: inline-size; }
/* the name column never shrinks below 4.5em, and the name stays on one line (it was 0 wide, so the localized All label broke into two characters). */
.font-scale-row { display: grid; grid-template-columns: minmax(4.5em, 1fr) auto 64px auto; align-items: center; gap: 8px; padding: 6px 4px; border-bottom: 1px var(--fg2-theme-solid, dashed) var(--fg2-line); }
/* A narrow pane: the name and its help take a line of their own and the stepper, 「approximately Npx」 and [Reset] sit under it. */
@container (max-width: 380px) {
  .font-scale-row { grid-template-columns: auto minmax(0, 1fr) auto; }
  .font-scale-name { grid-column: 1 / -1; }
}
.font-scale-row:hover { background: color-mix(in srgb, var(--fg2-text) 4%, transparent); border-radius: var(--fg2-theme-r, 5px); }
.font-scale-row.is-all { border-bottom-style: solid; }
.font-scale-name { display: flex; flex-direction: column; min-width: 0; }
.font-scale-label { font-weight: 700; color: var(--fg2-text); white-space: nowrap; }
.font-scale-help { font-size: var(--fg2-theme-fs-xs, 10.5px); color: var(--fg2-muted); line-height: 1.35; word-break: keep-all; overflow-wrap: anywhere; }
.font-scale-stepper { display: inline-flex; align-items: center; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-theme-r, 6px); overflow: hidden; }
.font-scale-step { width: 26px; height: 24px; border: 0; background: var(--fg2-panel); color: var(--fg2-text); font: inherit; font-size: 13px; cursor: pointer; }
.font-scale-step:hover:not(:disabled) { background: color-mix(in srgb, var(--fg2-blue, #4ba3ff) 18%, var(--fg2-panel)); }
.font-scale-step:disabled { opacity: 0.4; cursor: default; }
.font-scale-value { min-width: 46px; text-align: center; font-variant-numeric: tabular-nums; font-weight: 650; border-inline: 1px solid var(--fg2-line); line-height: 24px; }
.font-scale-px { color: var(--fg2-muted); font-size: 11px; text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.font-scale-reset { padding: 3px 9px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-theme-r, 5px); background: transparent; color: var(--fg2-text); font: inherit; font-size: 11px; cursor: pointer; white-space: nowrap; }
.font-scale-reset:hover:not(:disabled) { border-color: var(--fg2-blue, #4ba3ff); }
.font-scale-reset:disabled { opacity: 0.4; cursor: default; }
.font-scale-step:focus-visible, .font-scale-reset:focus-visible, .font-scale-link:focus-visible { outline: 2px solid var(--fg2-focus, #7cc0ff); outline-offset: 1px; }
.font-scale-status { margin: 0 0 6px; color: var(--fg2-muted); }
.font-scale-status.is-error { color: var(--fg2-theme-danger, var(--fg2-danger, #e5484d)); }
.font-scale-link { padding: 0; border: 0; background: none; color: var(--fg2-blue, #4ba3ff); font: inherit; text-decoration: underline; cursor: pointer; }
.font-scale-foot { margin: 10px 0 0; color: var(--fg2-muted); font-size: 11px; line-height: 1.5; }
</style>
