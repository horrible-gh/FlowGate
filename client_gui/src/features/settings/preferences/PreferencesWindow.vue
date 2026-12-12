<template>
  <ModelessShell ref="shell" kind="settings" kind-color="#94a3b8" :open="preferencesWindowUi.open" :minimized="preferencesWindowUi.minimized"
    :title="t('gui.settings.preferences.title')" :initial-x="initialX" :initial-y="initialY" :initial-width="initialWidth" :initial-height="initialHeight"
    :min-width="minWidth" :min-height="minHeight" @update:minimized="preferencesWindowUi.minimized = $event" @close="closePreferencesWindow">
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
// Preferences (F160-3): a modeless window — moved by its title bar, the screen behind stays usable — with three tabs:
// Font size / Show tab (F160-4) / Layout density (F160-4). [Reset all fonts] belongs to the Font size tab, so only that tab shows it.
// Open / close state is preferencesWindow.ts's, so every place that opens it reaches this one window.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { FONT_SCALE_AREAS, FONT_SCALE_DEFAULT, fontScale, uiZoom } from '@/core/display/fontScale'
import { modelessTaskbarHeight } from '@/core/overlay/modelessRegistry'
import DensityPanel from './DensityPanel.vue'
import FontScalePanel from './FontScalePanel.vue'
import TabVisibilityPanel from './TabVisibilityPanel.vue'
import { resetAllFontScale } from './fontScaleSettings'
import { PREFERENCES_TABS, closePreferencesWindow, preferencesWindowUi } from './preferencesWindow'

const { t } = useI18n()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const tabList = ref<HTMLElement | null>(null)

// F160-7: the shell zooms the title bar and the body by All but keeps the panel itself in viewport px, so the panel's size
// is the 100% size × All — then the body has the same CSS width and height at every All and the six rows read the same.
const BASE_WIDTH = 600
const BASE_HEIGHT = 430
const BASE_MIN_WIDTH = 360
const BASE_MIN_HEIGHT = 260

// The room the window has on screen: the whole viewport width, and the viewport height above the taskbar (whole px).
function usable(viewWidth: number, viewHeight: number): { width: number; height: number } {
  return { width: Math.max(0, Math.floor(viewWidth)), height: Math.max(0, Math.floor(viewHeight - modelessTaskbarHeight.value)) }
}
// Kept current so the minimum below follows a resized browser window.
const viewport = ref({ width: window.innerWidth, height: window.innerHeight })
function readViewport() {
  viewport.value = { width: window.innerWidth, height: window.innerHeight }
}
window.addEventListener('resize', readViewport)
onBeforeUnmount(() => window.removeEventListener('resize', readViewport))
// The minimum is 360 x 260 times All, but never more than the screen holds: on a small screen the window must still fit
// (the shell's resize drag raises the size to this minimum, so a minimum past the screen would push the window out).
const minWidth = computed(() => Math.min(BASE_MIN_WIDTH * uiZoom.value, usable(viewport.value.width, viewport.value.height).width))
const minHeight = computed(() => Math.min(BASE_MIN_HEIGHT * uiZoom.value, usable(viewport.value.width, viewport.value.height).height))

// The size the window takes when the user has not set one: the 100% size × All, held inside the screen. At 100% on an
// ordinary screen this is exactly the earlier 600 × 430. The last `min` is the room the screen really has (width, and height
// above the taskbar): it wins over the enlarged minimum, so on a small screen the window is smaller than 360 × 260 × All
// rather than hanging past the screen edge (e.g. 500 × 300 at 150% gives 500 × 300, not 540 × 390).
function fitSize(zoom: number): { width: number; height: number } {
  const room = usable(window.innerWidth, window.innerHeight)
  return {
    width: Math.round(Math.min(BASE_WIDTH * zoom, Math.max(BASE_MIN_WIDTH * zoom, window.innerWidth - 48), room.width)),
    height: Math.round(Math.min(BASE_HEIGHT * zoom, Math.max(BASE_MIN_HEIGHT * zoom, window.innerHeight - 160), room.height)),
  }
}

// Where a window of this size opens: over the Canvas column, clear of the left Dock (up to 300 / 120 from the corner, at least
// 24 from the edge), but never so far that its right or bottom edge leaves the room. When the room is less than the size plus
// the margin, the margin shrinks to what is left (to 0 when the window fills the screen), so the whole window stays visible.
function placeFor(size: { width: number; height: number }): { x: number; y: number } {
  const room = usable(window.innerWidth, window.innerHeight)
  const freeX = Math.max(0, room.width - size.width)
  const freeY = Math.max(0, room.height - size.height)
  return {
    x: Math.max(Math.min(24, freeX), Math.min(300, freeX - 24)),
    y: Math.max(Math.min(24, freeY), Math.min(120, freeY - 80)),
  }
}

// Opens over the Canvas column, clear of the left Dock, at a width the six rows read well in.
const first = fitSize(uiZoom.value)
const initialWidth = first.width
const initialHeight = first.height
const firstPlace = placeFor(first)
const initialX = firstPlace.x
const initialY = firstPlace.y
// The size this window last set itself. A window still at that size was not resized by the user, so it follows All.
let applied = { width: initialWidth, height: initialHeight }

// All changed (or the window opened) while the window is up: an untouched window takes the new fitted size; one the user
// resized keeps its size, only held at or above the new minimum. The place stays, pulled back inside the screen.
function refit() {
  const current = shell.value?.geometry()
  if (!current) return
  const untouched = Math.abs(current.width - applied.width) < 1 && Math.abs(current.height - applied.height) < 1
  const size = untouched
    ? fitSize(uiZoom.value)
    : { width: Math.max(current.width, minWidth.value), height: Math.max(current.height, minHeight.value) }
  // The place is pulled inside the screen even when the size did not change: the screen may have shrunk while the window was
  // closed, and the shell's own on-open clamp only keeps part of the title bar in view, so a same-size window could still hang
  // past the right or bottom edge. Only when neither size nor place needs a change is there nothing to do.
  const x = Math.max(0, Math.min(current.x, window.innerWidth - size.width))
  const y = Math.max(0, Math.min(current.y, window.innerHeight - modelessTaskbarHeight.value - size.height))
  const sameSize = Math.abs(size.width - current.width) < 0.5 && Math.abs(size.height - current.height) < 0.5
  if (sameSize && Math.abs(x - current.x) < 0.5 && Math.abs(y - current.y) < 0.5) return
  if (untouched) applied = size
  shell.value?.setGeometry({ x, y, ...size })
}
watch([uiZoom, () => preferencesWindowUi.open], refit, { flush: 'post' })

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
