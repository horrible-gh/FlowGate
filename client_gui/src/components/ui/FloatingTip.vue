<template>
  <Teleport to="body">
    <div v-if="open && anchor" :id="id" ref="el" class="fg-floating-tip" role="tooltip" :style="style" :data-test="dataTest">
      <slot />
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// A hover / focus bubble drawn on the page body, so a card or a panel that hides
// its overflow never clips it. It sits under `below` (default: the anchor) with its up arrow pointing at the anchor's
// middle, kept inside the window. The host owns `open` (its pointer and keyboard focus) and points at it with
// aria-describedby = `id`; the bubble itself takes no pointer.
// Opened from the Designer, the bubble follows its overall font size zoom (`popupZoom`, 1 elsewhere); its
// place and arrow are worked out in viewport px and divided by that zoom when drawn (`popupPx`).
import { computed, nextTick, ref, watch } from 'vue'
import { popupPx, popupZoom, zoomStyle } from '../../core/display/fontScale'

const props = defineProps<{ open: boolean; anchor: HTMLElement | null; below?: HTMLElement | null; id?: string; dataTest?: string }>()

const el = ref<HTMLElement | null>(null)
const pos = ref({ top: 0, left: 0, arrow: 16 })
const GAP = 8
const MARGIN = 8
const ARROW_INSET = 16

function place(): void {
  const anchor = props.anchor
  if (!anchor) return
  const a = anchor.getBoundingClientRect()
  const b = (props.below ?? anchor).getBoundingClientRect()
  const zoom = popupZoom()
  const center = a.left + a.width / 2
  // its drawn width in viewport px (offsetWidth is in its own, unzoomed px)
  const width = (zoom === 1 ? el.value?.offsetWidth : el.value?.getBoundingClientRect().width) ?? 0
  const maxLeft = Math.max(MARGIN, window.innerWidth - MARGIN - width)
  const left = Math.min(Math.max(MARGIN, center - ARROW_INSET * zoom), maxLeft)
  const arrow = width > 0 ? Math.min(Math.max(10 * zoom, center - left), width - 10 * zoom) : Math.max(10 * zoom, center - left)
  pos.value = { top: b.bottom + GAP * zoom, left, arrow }
}

watch(() => [props.open, props.anchor] as const, async ([open]) => {
  if (!open) return
  place()
  await nextTick()
  place()                                   // again with its own width, to keep it inside the window
}, { immediate: true })

const style = computed(() => {
  const zoom = popupZoom()
  return {
    top: popupPx(pos.value.top, zoom),
    left: popupPx(pos.value.left, zoom),
    '--fg-tip-arrow': popupPx(pos.value.arrow, zoom),
    ...zoomStyle(zoom),
  }
})
</script>

<style>
.fg-floating-tip {
  position: fixed;
  z-index: 10000;
  max-width: 380px;
  padding: 8px 11px;
  border: 1px solid var(--fg2-theme-line-strong, #33496f);
  border-radius: 8px;
  background: var(--fg2-theme-panel, #0f1a2e);
  color: var(--fg2-text, #e5edf7);
  font-size: 12px;
  line-height: 1.5;
  text-align: left;
  white-space: normal;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  pointer-events: none;
}

.fg-floating-tip::before {
  content: '';
  position: absolute;
  top: -6px;
  left: calc(var(--fg-tip-arrow, 16px) - 6px);
  width: 10px;
  height: 10px;
  border-top: 1px solid var(--fg2-theme-line-strong, #33496f);
  border-left: 1px solid var(--fg2-theme-line-strong, #33496f);
  background: var(--fg2-theme-panel, #0f1a2e);
  transform: rotate(45deg);
}
</style>
