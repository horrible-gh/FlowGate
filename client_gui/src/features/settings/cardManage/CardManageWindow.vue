<template>
  <ModelessShell ref="shell" kind-color="#f0a23a" :open="cardManageWindowUi.open" :minimized="cardManageWindowUi.minimized" :title="title"
    :initial-x="48" :initial-y="initialY" :initial-width="initialWidth" :initial-height="initialHeight" :min-width="360" :min-height="300"
    @update:minimized="cardManageWindowUi.minimized = $event" @close="closeCardManageWindow">
    <div class="card-manage-window" data-test="card-manage-window" :data-tab="cardManageWindowUi.tab">
      <div ref="content" class="card-manage-content">
        <Tabs :tabs="tabs" :model-value="cardManageWindowUi.tab" :aria-label="t('gui.taskbar.group_cards')" class="card-manage-tabs" data-test="card-manage-tabs" @update:model-value="selectTab" />
        <CardRunPanel v-if="cardManageWindowUi.tab === 'run'" :flow-id="flowId" in-window />
        <CardCountPanel v-else :flow-id="flowId" />
      </div>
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
import { uiZoom } from '@/core/display/fontScale'
import { modelessTaskbarHeight } from '@/core/overlay/modelessRegistry'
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
// The screen's room above the taskbar: only a tab taller than this scrolls inside the window.
const maxHeight = () => Math.max(0, Math.floor(window.innerHeight - modelessTaskbarHeight.value))
const initialHeight = Math.min(510, maxHeight())
// Opens above the taskbar, clear of the menu board's place.
const initialY = Math.max(0, Math.min(Math.max(70, window.innerHeight - initialHeight - 90), maxHeight() - initialHeight))
// Height fits the shown tab (on open, tab change, as it lays out) with the bottom edge kept, until the person resizes it.
const content = ref<HTMLElement | null>(null)
let following = false
let fittedHeight = 0
let observer: ResizeObserver | null = null
function padding(el: HTMLElement): number {
  const style = window.getComputedStyle(el)
  return (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0)
}
function fit(): void {
  const handle = shell.value
  const el = content.value
  const wrap = el?.parentElement
  const body = el?.closest<HTMLElement>('.ui-modeless-body')
  const panel = el?.closest<HTMLElement>('.ui-modeless-panel')
  if (!following || !handle || !el || !wrap || !body || !panel || el.offsetHeight === 0 || panel.offsetHeight === 0) return
  const current = handle.geometry()
  if (fittedHeight && current.height !== fittedHeight) { following = false; return }
  const chrome = panel.getBoundingClientRect().height - body.getBoundingClientRect().height
  const room = maxHeight()
  // Paddings are the body's CSS px, which the shell zooms by uiZoom; rects and the window's geometry are viewport px.
  const height = Math.min(room, Math.ceil(chrome + (padding(body) + padding(wrap)) * uiZoom.value + el.getBoundingClientRect().height))
  const y = Math.max(0, Math.min(current.y + current.height, room) - height)
  if (height !== current.height || y !== current.y) handle.setGeometry({ ...current, y, height })
  fittedHeight = height
}
function refit(): void {
  following = true
  fittedHeight = 0
  fit()
}
watch(content, (el) => {
  observer?.disconnect()
  observer = null
  if (!el) return
  refit()
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(() => fit())
    observer.observe(el)
  }
}, { flush: 'post' })
watch(() => cardManageWindowUi.tab, refit, { flush: 'post' })
// Asked for again while open (taskbar card, card settings): the window comes to the front.
watch(() => cardManageWindowUi.raise, () => shell.value?.bringToFront())
// The window belongs to the Designer that mounts it: leaving the Designer closes it.
onBeforeUnmount(() => {
  observer?.disconnect()
  closeCardManageWindow()
})
</script>
<style scoped>
.card-manage-window { height: 100%; min-height: 0; overflow: auto; padding: 4px 2px; font-size: 13px; }
.card-manage-tabs { margin-bottom: 10px; }
.card-manage-content { display: flow-root; }
</style>
