<template>
  <!-- the large view of an image list (a modal, closed with Esc, the backdrop or ✕), shared by the
       message images and the composer thumbnails. -->
  <Teleport to="body">
    <div
      v-if="current"
      ref="dialogEl"
      class="tl-imgview"
      :class="{ 'tl-imgview--zoomable': zoomable }"
      :style="[{ zIndex }, isPaneShown(pane) ? undefined : HIDDEN_PANE_STYLE]"
      :inert="!isPaneShown(pane) || undefined"
      data-test="tl-image-viewer"
      role="dialog"
      aria-modal="true"
      :aria-label="t('gui.conversation.image.viewer')"
      @pointerdown="backdropPress = $event.target === $event.currentTarget"
      @pointerup="backdropPress = backdropPress && $event.target === $event.currentTarget"
      @click.self="backdropPress && emit('close')"
      @wheel="onWheel"
    >
      <a
        v-if="current.url"
        class="tl-imgview-download"
        data-test="tl-image-download"
        :href="current.url"
        :download="current.name"
        :aria-label="t('gui.conversation.image.download')"
        :title="t('gui.conversation.image.download')"
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 4v11m-5-5 5 5 5-5M5 16v4h14v-4" />
        </svg>
      </a>
      <button ref="closeEl" type="button" class="tl-imgview-close" data-test="tl-image-close" :aria-label="t('gui.conversation.close')" @click="emit('close')">✕</button>
      <button v-if="images.length > 1" type="button" class="tl-imgview-nav tl-imgview-prev" data-test="tl-image-prev" :aria-label="t('gui.conversation.image.prev')" @click="step(-1)">‹</button>
      <img
        v-if="current.url"
        ref="picEl"
        class="tl-imgview-pic"
        :class="{ 'tl-imgview-pic--zoomed': zoomable && zoom > 1 }"
        data-test="tl-image-full"
        :style="zoomable ? picStyle : undefined"
        :draggable="zoomable ? false : undefined"
        :src="current.url"
        :alt="t('gui.conversation.image.alt', { n: index + 1 })"
        @contextmenu.stop
        @dblclick="zoomable && toggleActual()"
        @pointerdown="zoomable && panStart($event)"
        @pointermove="zoomable && panMove($event)"
        @pointerup="zoomable && panEnd($event)"
        @pointercancel="zoomable && panEnd($event)"
      />
      <span v-else class="tl-imgview-note">{{ t('gui.conversation.image.load_failed') }}</span>
      <button v-if="images.length > 1" type="button" class="tl-imgview-nav tl-imgview-next" data-test="tl-image-next" :aria-label="t('gui.conversation.image.next')" @click="step(1)">›</button>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { currentPane, HIDDEN_PANE_STYLE, isPaneShown, usePane } from '@/core/overlay/panes'
import { allocateOverlayZIndex } from '@/core/overlay/zIndex'

const props = defineProps<{
  images: readonly { id: string; url: string | null; name: string }[]
  index: number
  /** Opt-in (the evidence window): wheel zooms, double-click or 1 toggles the actual size (1:1), a zoomed picture is dragged. */
  zoomable?: boolean
}>()

const emit = defineEmits<{ 'update:index': [index: number]; close: [] }>()

const { t } = useI18n()

// Drawn over the workspace tab it was opened in only; over another tab it leaves the keys alone.
const pane = usePane() ?? currentPane.value
const current = computed(() => props.images[props.index] ?? null)
const closeEl = ref<HTMLButtonElement | null>(null)
const dialogEl = ref<HTMLElement | null>(null)
const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
// Above every window opened before it (the evidence window is a Modeless window at 10000+), like the other overlays.
const zIndex = allocateOverlayZIndex()

// Zoom (only when `zoomable`): 1 = the picture fitted to the screen, as the viewer always showed it.
const picEl = ref<HTMLImageElement | null>(null)
const zoom = ref(1), panX = ref(0), panY = ref(0)
const MAX_ZOOM = 16
const picStyle = computed(() => ({ transform: `translate(${panX.value}px, ${panY.value}px) scale(${zoom.value})` }))
function resetZoom(): void { zoom.value = 1; panX.value = 0; panY.value = 0 }
function setZoom(next: number): void {
  zoom.value = Math.min(Math.max(next, 1), MAX_ZOOM)
  if (zoom.value === 1) { panX.value = 0; panY.value = 0 }
}
/** The zoom at which one picture pixel is one screen pixel (1 when the size cannot be read). */
function actualZoom(): number {
  const pic = picEl.value
  return pic && pic.offsetWidth > 0 && pic.naturalWidth > 0 ? Math.max(pic.naturalWidth / pic.offsetWidth, 1) : 1
}
function toggleActual(): void {
  if (zoom.value === 1) setZoom(actualZoom())
  else resetZoom()
}
function onWheel(event: WheelEvent): void {
  if (!props.zoomable || !current.value?.url) return
  event.preventDefault()
  setZoom(zoom.value * Math.exp(-event.deltaY * 0.0015))
}
let dragFrom: { x: number; y: number; panX: number; panY: number } | null = null
function panStart(event: PointerEvent): void {
  if (zoom.value <= 1) return
  dragFrom = { x: event.clientX, y: event.clientY, panX: panX.value, panY: panY.value }
  ;(event.currentTarget as HTMLElement | null)?.setPointerCapture?.(event.pointerId)
}
function panMove(event: PointerEvent): void {
  if (!dragFrom) return
  panX.value = dragFrom.panX + event.clientX - dragFrom.x
  panY.value = dragFrom.panY + event.clientY - dragFrom.y
}
function panEnd(event: PointerEvent): void {
  if (!dragFrom) return
  dragFrom = null
  ;(event.currentTarget as HTMLElement | null)?.releasePointerCapture?.(event.pointerId)
}
// A drag between the picture and the backdrop also ends in a click on the backdrop (their common ancestor),
// so the backdrop closes the viewer only when the press both starts and ends on it.
const backdropPress = ref(false)
// Another picture starts fitted again.
watch(() => props.index, resetZoom)

function step(delta: number): void {
  if (props.images.length === 0) return
  emit('update:index', (props.index + delta + props.images.length) % props.images.length)
}

// Keep Tab / Shift+Tab inside the dialog while it is open, so a thumbnail behind it can't be focused
// and activated from the keyboard (which would open a second viewer over this one).
function trapTab(event: KeyboardEvent): void {
  const root = dialogEl.value
  if (!root) return
  const items = Array.from(root.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'))
  event.preventDefault()
  if (items.length === 0) return
  const at = items.findIndex((item) => item === document.activeElement)
  const next = at < 0 ? (event.shiftKey ? items.length - 1 : 0) : (at + (event.shiftKey ? -1 : 1) + items.length) % items.length
  items[next].focus()
}

function onKey(event: KeyboardEvent): void {
  if (!isPaneShown(pane)) return
  if (event.key === 'Escape') {
    event.stopPropagation()
    emit('close')
  } else if (event.key === 'Tab') trapTab(event)
  else if (event.key === 'ArrowLeft') step(-1)
  else if (event.key === 'ArrowRight') step(1)
  else if (event.key === '1' && props.zoomable) toggleActual()
}

onMounted(() => {
  document.addEventListener('keydown', onKey, true)
  void nextTick(() => closeEl.value?.focus())
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKey, true)
  void nextTick(() => opener?.focus?.())
})
</script>

<style scoped>
.tl-imgview button:focus-visible,
.tl-imgview-download:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.tl-imgview {
  position: fixed;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.78);
}

.tl-imgview-pic {
  max-width: 92vw;
  max-height: 90vh;
  object-fit: contain;
  background: #111;
}

.tl-imgview-note {
  color: #fff;
}

/* A zoomed picture is clipped to the screen and dragged; the controls stay above it. */
.tl-imgview--zoomable {
  overflow: hidden;
}

.tl-imgview-pic--zoomed {
  cursor: grab;
}

.tl-imgview-close,
.tl-imgview-download,
.tl-imgview-nav {
  position: absolute;
  z-index: 1;
  border: 1px solid rgba(255, 255, 255, 0.4);
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  cursor: pointer;
  width: 34px;
  height: 34px;
  font-size: 16px;
  line-height: 1;
  box-sizing: border-box;
  display: grid;
  place-items: center;
  padding: 0;
  transition: background 120ms ease, border-color 120ms ease;
}

.tl-imgview-close:hover,
.tl-imgview-download:hover,
.tl-imgview-nav:hover {
  background: rgba(255, 255, 255, 0.18);
  border-color: rgba(255, 255, 255, 0.75);
}

.tl-imgview-download {
  top: 14px;
  right: 56px;
  text-decoration: none;
}

.tl-imgview-close {
  top: 14px;
  right: 14px;
}

.tl-imgview-nav {
  top: 50%;
  transform: translateY(-50%);
  font-size: 22px;
}

.tl-imgview-prev {
  left: 14px;
}

.tl-imgview-next {
  right: 14px;
}
</style>
