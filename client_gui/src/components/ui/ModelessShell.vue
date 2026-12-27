<template>
  <Teleport to="body">
    <div
      v-if="open"
      v-show="!(isMinimized && modelessTaskbarHeight > 0)"
      ref="panelRef"
      :data-taskbar-style="drawnModelessStyle"
      class="ui-modeless-panel"
      :class="{ 'is-minimized': isMinimized, 'is-fullscreen': fullscreen }"
      :style="[panelStyle, paneShown ? undefined : HIDDEN_PANE_STYLE]"
      :inert="!paneShown || undefined"
      tabindex="-1"
      @mousedown="bringToFront"
      @keydown.esc="onEscape"
    >
      <div class="ui-modeless-titlebar" :style="titleZoomStyle" @mousedown="onTitlebarMouseDown">
        <svg v-if="drawnModelessStyle === 'flowgate'" class="ui-modeless-kind" viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS[modelessKindOf({ kind, color: kindColor })]" /></svg>
        <span class="ui-modeless-title" :title="headerTitle || undefined">
          <slot name="header">{{ title }}</slot>
        </span>
        <span class="ui-modeless-titlebar-actions">
          <slot name="actions" />
          <IconButton
            :label="isMinimized ? restoreName : minimizeName"
            variant="ghost"
            size="sm"
            :data-modeless-action="isMinimized ? 'restore' : 'minimize'"
            @mousedown.stop
            @click="setMinimized(!isMinimized)"
          >
            <span aria-hidden="true">{{ isMinimized ? '□' : '−' }}</span>
          </IconButton>
          <IconButton :label="closeName" variant="ghost" size="sm" :disabled="closeDisabled" data-modeless-action="close" @mousedown.stop @click="emit('close')">
            <span aria-hidden="true">{{ '×' }}</span>
          </IconButton>
        </span>
      </div>
      <div v-show="!isMinimized" class="ui-modeless-body" :style="bodyZoomStyle">
        <slot />
      </div>
      <div
        v-if="resizable && !isMinimized && !fullscreen"
        class="ui-modeless-resize-handle"
        @mousedown.stop="onResizeMouseDown"
      />
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// Domain-free non-blocking overlay shell. Coexists with the base screen —
// no backdrop, no focus trap, background stays fully interactive. Owns only position/
// size/minimized/open-close/drag-resize lifecycle; it knows nothing about Git branches,
// AI runs, Projects, Documents or Approvals.
import { computed, nextTick, onBeforeUnmount, ref, watch, watchEffect } from 'vue'
import i18n from '@shared/i18n'
import IconButton from './IconButton.vue'
import { drawnModelessStyle, KIND_ICONS, modelessKindOf, modelessTaskbarHeight, registerModeless, unregisterModeless, type ModelessKind } from '../../core/overlay/modelessRegistry'
import { allocateOverlayZIndex } from '../../core/overlay/zIndex'
import { captureFocusedElement, returnFocusTo } from '../../core/overlay/focusReturn'
import { useDevice } from '../../core/device'
import { areaZoom, uiZoom, zoomStyle, type FontScaleRegion } from '../../core/display/fontScale'
import { currentPane, DESIGNER_PANE, HIDDEN_PANE_STYLE, isPaneShown, usePane } from '../../core/overlay/panes'

const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    kindColor?: string
    // What the window is about (its taskbar icon) and a short mark that tells same-kind windows apart there.
    // Left unset, the kind follows the kind colour.
    kind?: ModelessKind
    badge?: string
    initialX?: number
    initialY?: number
    initialWidth?: number
    initialHeight?: number
    minWidth?: number
    minHeight?: number
    draggable?: boolean
    resizable?: boolean
    closeOnEscape?: boolean
    // The window cannot be closed for now (its caller is writing): neither × nor Escape asks for it.
    closeDisabled?: boolean
    // Takes the whole screen as on a phone, also where the screen counts as a desktop (the PC view of a phone, a
    // narrow window).
    fillScreen?: boolean
    // Optional `v-model:minimized`: a caller that owns the minimized
    // state (e.g. a window list shown elsewhere) passes it in and hears every toggle. Left
    // unset, the shell keeps minimized state to itself exactly as before.
    minimized?: boolean
    // explicit accessible names for the shell's own controls. Each one
    // given wins over the default, which follows the app's current language (gui.common.*).
    minimizeLabel?: string
    restoreLabel?: string
    closeLabel?: string
    // The Designer font size area the window's content belongs to (documents, code). The title bar and the body
    // follow the overall font scale while a Designer is on screen; the body also follows this area's value. The panel itself is never
    // zoomed, so its place and size stay in viewport px and dragging / resizing are unchanged.
    fontArea?: FontScaleRegion
  }>(),
  {
    title: '',
    kindColor: 'var(--fg2-accent, #6478dc)',
    kind: undefined,
    badge: undefined,
    initialX: 120,
    initialY: 120,
    initialWidth: 420,
    initialHeight: 320,
    minWidth: 240,
    minHeight: 160,
    draggable: true,
    resizable: true,
    closeOnEscape: true,
    minimized: undefined,
    minimizeLabel: undefined,
    restoreLabel: undefined,
    closeLabel: undefined,
    fontArea: undefined,
  },
)

const emit = defineEmits<{ close: []; 'update:minimized': [value: boolean] }>()

// On a phone every window takes the whole screen, elsewhere only one that asks for it; nothing is dragged or resized there.
const { isPhone } = useDevice()
const fullscreen = computed(() => isPhone.value || props.fillScreen)

// the default accessible names read the shared i18n instance directly
// (this shell is domain-free and is mounted with or without the app's i18n plugin), so they
// follow a language switch while the window stays open. The English words remain only as the
// last resort when the app catalog is not registered at all.
function controlName(key: string, last: string): string {
  return i18n.global.te(key) ? String(i18n.global.t(key)) : last
}
const minimizeName = computed(() => props.minimizeLabel ?? controlName('gui.common.minimize', 'Minimize'))
const restoreName = computed(() => props.restoreLabel ?? controlName('gui.common.restore', 'Restore'))
const closeName = computed(() => props.closeLabel ?? controlName('gui.common.close', 'Close'))

// The workspace tab the window belongs to: the one it is mounted in, else (a window the App mounts) the one it was
// opened or last asked for in. Over any other tab it is not drawn, and is the same again on return. Only the
// Designer's windows follow the Designer's font size.
const ownPane = usePane()
const pane = ref<string | null>(ownPane ?? currentPane.value)
const paneShown = computed(() => isPaneShown(pane.value))
const zoom = computed(() => (pane.value === null || pane.value === DESIGNER_PANE ? uiZoom.value : 1))
const titleZoomStyle = computed(() => zoomStyle(zoom.value))
const bodyZoomStyle = computed(() => zoomStyle(zoom.value * (props.fontArea ? areaZoom(props.fontArea) : 1)))

const panelRef = ref<HTMLElement | null>(null)
const registryId = Symbol('modeless')
const headerTitle = ref('')
let titleObserver: MutationObserver | null = null
watch(panelRef, (panel) => {
  titleObserver?.disconnect()
  const title = panel?.querySelector('.ui-modeless-title')
  const update = () => { headerTitle.value = title?.textContent?.trim() ?? '' }
  update()
  if (title && typeof MutationObserver !== 'undefined') {
    titleObserver = new MutationObserver(update)
    titleObserver.observe(title, { childList: true, subtree: true, characterData: true })
  }
}, { flush: 'post' })
const x = ref(props.initialX)
const y = ref(props.initialY)
const width = ref(props.initialWidth)
const height = ref(props.initialHeight)
const localMinimized = ref(props.minimized ?? false)
const zIndex = ref(0)

// A controlled `minimized` wins; the local ref only follows it so an uncontrolled shell
// behaves exactly as it always did.
const isMinimized = computed(() => (props.minimized === undefined ? localMinimized.value : props.minimized))

watch(
  () => props.minimized,
  (value) => {
    if (value !== undefined) localMinimized.value = value
  },
)

function setMinimized(value: boolean): void {
  localMinimized.value = value
  emit('update:minimized', value)
}

watchEffect(() => {
  if (!props.open) { unregisterModeless(registryId); return }
  registerModeless({ id: registryId, title: props.title || headerTitle.value || 'Window',
    color: props.kindColor, kind: props.kind, badge: props.badge, minimized: isMinimized.value, hidden: !paneShown.value, restore: () => {
      setMinimized(false)
      bringToFront()
      void nextTick(() => panelRef.value?.focus({ preventScroll: true }))
    } })
})
watch(modelessTaskbarHeight, () => { if (props.open) clampPosition() })
watch(isMinimized, (value, old) => { if (old && !value) bringToFront() })

// Keeps at least this many px of the titlebar reachable so a panel dragged toward an
// edge can never fully leave the viewport (the earlier implementation "Minimum constraints to prevent disappearing
// completely outside the viewport").
const MIN_VISIBLE = 80

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function clampPosition(): void {
  const viewportWidth = window.innerWidth
  const viewportHeight = window.innerHeight - modelessTaskbarHeight.value
  x.value = clamp(x.value, -(width.value - MIN_VISIBLE), Math.max(0, viewportWidth - MIN_VISIBLE))
  y.value = clamp(y.value, 0, Math.max(0, viewportHeight - MIN_VISIBLE))
}

const panelStyle = computed(() => fullscreen.value ? { '--modeless-kind-color': props.kindColor, zIndex: zIndex.value } : ({
  '--modeless-kind-color': props.kindColor,
  maxHeight: modelessTaskbarHeight.value > 0 ? `calc(100vh - ${y.value + modelessTaskbarHeight.value}px)` : undefined,
  left: `${x.value}px`,
  top: `${y.value}px`,
  width: `${width.value}px`,
  height: isMinimized.value ? 'auto' : `${height.value}px`,
  zIndex: zIndex.value,
}))

function bringToFront(): void {
  pane.value = ownPane ?? currentPane.value
  zIndex.value = allocateOverlayZIndex()
}

/* ──────────────────────────────── drag ──────────────────────────────────── */

let dragging = false
let dragStartX = 0
let dragStartY = 0
let originX = 0
let originY = 0

function onTitlebarMouseDown(event: MouseEvent): void {
  bringToFront()
  if (!props.draggable || fullscreen.value) return
  dragging = true
  dragStartX = event.clientX
  dragStartY = event.clientY
  originX = x.value
  originY = y.value
  document.addEventListener('mousemove', onDragMove)
  document.addEventListener('mouseup', onDragEnd)
}

function onDragMove(event: MouseEvent): void {
  if (!dragging) return
  x.value = originX + (event.clientX - dragStartX)
  y.value = originY + (event.clientY - dragStartY)
  clampPosition()
}

function onDragEnd(): void {
  dragging = false
  document.removeEventListener('mousemove', onDragMove)
  document.removeEventListener('mouseup', onDragEnd)
}

/* ─────────────────────────────── resize ─────────────────────────────────── */

let resizing = false
let resizeStartX = 0
let resizeStartY = 0
let originWidth = 0
let originHeight = 0

function onResizeMouseDown(event: MouseEvent): void {
  if (!props.resizable) return
  bringToFront()
  resizing = true
  resizeStartX = event.clientX
  resizeStartY = event.clientY
  originWidth = width.value
  originHeight = height.value
  document.addEventListener('mousemove', onResizeMove)
  document.addEventListener('mouseup', onResizeEnd)
}

function onResizeMove(event: MouseEvent): void {
  if (!resizing) return
  width.value = Math.max(props.minWidth, originWidth + (event.clientX - resizeStartX))
  height.value = Math.max(props.minHeight, originHeight + (event.clientY - resizeStartY))
  clampPosition()
}

function onResizeEnd(): void {
  resizing = false
  document.removeEventListener('mousemove', onResizeMove)
  document.removeEventListener('mouseup', onResizeEnd)
}

/* ────────────────────────────────── ESC ─────────────────────────────────── */
// A separate contract from ModalShell: this listens on the panel itself,
// not on `document`, so ESC only closes the panel while focus is inside it and never
// while the user is typing somewhere else on the still-interactive base screen.
function onEscape(): void {
  if (!props.closeOnEscape || props.closeDisabled) return
  emit('close')
}

/* ───────────────────────────── open / close ─────────────────────────────── */
// No focus trap and no forced initial focus (the earlier implementation "No focus trap" /
// "Explicit focus policy"): opening never steals focus from whatever the user is doing on
// the base screen. Closing returns focus to the trigger only as a courtesy, and only
// if focus was still inside this panel — if the user had already moved on, forcing
// focus back to the trigger would undo their own navigation.
let triggerElement: HTMLElement | null = null

watch(
  () => props.open,
  (isOpen, wasOpen) => {
    if (isOpen && !wasOpen) {
      if (wasOpen === false) setMinimized(false)
      triggerElement = captureFocusedElement()
      bringToFront()
      // `initialX`/`initialY` are the caller's values, unchecked against the current
      // viewport — clamp immediately on open, not just once a drag/resize happens,
      // otherwise a panel opened with an off-screen initial position is invisible from
      // the start.
      clampPosition()
      window.addEventListener('resize', clampPosition)
    } else if (!isOpen && wasOpen) {
      window.removeEventListener('resize', clampPosition)
      const active = document.activeElement
      const focusWasInside = panelRef.value != null && active instanceof Node && panelRef.value.contains(active)
      if (focusWasInside) returnFocusTo(triggerElement)
      triggerElement = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  unregisterModeless(registryId)
  titleObserver?.disconnect()
  window.removeEventListener('resize', clampPosition)
  document.removeEventListener('mousemove', onDragMove)
  document.removeEventListener('mouseup', onDragEnd)
  document.removeEventListener('mousemove', onResizeMove)
  document.removeEventListener('mouseup', onResizeEnd)
})

// `geometry()` / `setGeometry()` let a caller read and set the panel's place
// and size after it was created (the initial props are read once) — the Git window fits itself to a
// smaller viewport this way without re-creating its body. `setGeometry` takes the size as given, so
// a caller may go below `minWidth` / `minHeight` to stay on a small screen; the position is clamped
// as a drag would be.
function geometry(): { x: number; y: number; width: number; height: number } {
  return { x: x.value, y: y.value, width: width.value, height: height.value }
}

function setGeometry(next: { x: number; y: number; width: number; height: number }): void {
  x.value = next.x
  y.value = next.y
  width.value = next.width
  height.value = next.height
  clampPosition()
}

// the optional `actions` slot puts a caller's own titlebar buttons right before
// minimize / close (the document window's ✎), and `bringToFront()` lets a caller raise a panel that is
// already open (a second request for the same document). Both stay domain-free.
defineExpose({ bringToFront, geometry, setGeometry })
</script>

<style scoped>
.ui-modeless-panel {
  position: fixed;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  background: var(--fg2-panel);
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-overlay-radius);
  box-shadow: var(--fg2-overlay-shadow);
  overflow: hidden;
  outline: none;
  /* One close-hover red for every style, from the app palette rather than any OS. */
  --modeless-close-hover: #d64a5c;
}

.ui-modeless-titlebar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 8px 8px 14px;
  border-bottom: 1px solid var(--fg2-line);
  cursor: move;
  user-select: none;
  flex: none;
}

/* Window looks per taskbar style. Every look is drawn here in CSS with the app's own colours: no OS
   images, icons, fonts or exact OS colour values, and − / × keep the same place and order in every style. */

/* FlowGate: the kind of window is the colour of the icon before its title. */
.ui-modeless-panel[data-taskbar-style="flowgate"] {
  background: var(--fg2-side);
}

[data-taskbar-style="flowgate"] .ui-modeless-titlebar {
  background: var(--fg2-panel);
}

[data-taskbar-style="flowgate"] .ui-modeless-title {
  min-width: 0;
  margin-right: auto;
}

.ui-modeless-kind {
  flex: none;
  width: 16px;
  height: 16px;
  fill: none;
  stroke: var(--modeless-kind-color);
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}

/* Modern: flat title bar, rounder window, no kind stripe. */
.ui-modeless-panel[data-taskbar-style="modern"] {
  border-radius: 10px;
  border-color: var(--fg2-line);
}

[data-taskbar-style="modern"] .ui-modeless-titlebar {
  padding: 6px 6px 6px 14px;
  border-bottom-color: transparent;
  background: color-mix(in srgb, var(--fg2-text) 4%, var(--fg2-panel));
}

[data-taskbar-style="modern"] .ui-modeless-titlebar-actions :deep(button) {
  border-radius: 6px;
}

[data-taskbar-style="modern"] .ui-modeless-titlebar-actions :deep([data-modeless-action="close"]:hover) {
  background: var(--modeless-close-hover);
  color: #fff;
}

/* Dock: rounder window with a soft shadow, centred title, small round − and × on the right in one quiet colour. */
.ui-modeless-panel[data-taskbar-style="dock"] {
  border-radius: 12px;
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.42);
}

[data-taskbar-style="dock"] .ui-modeless-titlebar {
  /* The left padding matches the button group so the centred title sits in the middle of the window. */
  padding: 6px 10px 6px 62px;
  background: color-mix(in srgb, var(--fg2-text) 5%, var(--fg2-panel));
}

[data-taskbar-style="dock"] .ui-modeless-title {
  flex: 1;
  min-width: 0;
  text-align: center;
}

.ui-modeless-panel[data-taskbar-style="dock"] .ui-modeless-titlebar-actions :deep([data-modeless-action]) {
  width: 22px;
  min-width: 0;
  height: 22px;
  min-height: 0;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: color-mix(in srgb, var(--fg2-text) 12%, transparent);
  color: var(--fg2-muted);
  font-size: 13px;
  line-height: 1;
}

.ui-modeless-panel[data-taskbar-style="dock"] .ui-modeless-titlebar-actions :deep([data-modeless-action]:hover),
.ui-modeless-panel[data-taskbar-style="dock"] .ui-modeless-titlebar-actions :deep([data-modeless-action]:focus-visible) {
  background: color-mix(in srgb, var(--fg2-text) 22%, transparent);
  color: var(--fg2-text);
}

.ui-modeless-panel[data-taskbar-style="dock"] .ui-modeless-titlebar-actions :deep([data-modeless-action="close"]:hover) {
  background: var(--modeless-close-hover);
  color: #fff;
}

/* Classic: a deep navy title bar with a white title; − and × are equal square buttons on the right. */
.ui-modeless-panel[data-taskbar-style="classic"] {
  border-radius: 6px;
  border-color: #34507a;
  box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.5), 0 14px 34px rgba(0, 0, 0, 0.55);
}

[data-taskbar-style="classic"] .ui-modeless-titlebar {
  padding: 4px 6px 4px 12px;
  border-bottom-color: #2a4266;
  background: linear-gradient(180deg, #33527f, #223b5f);
}

[data-taskbar-style="classic"] .ui-modeless-title {
  color: #fff;
}

[data-taskbar-style="classic"] .ui-modeless-titlebar-actions :deep(button) {
  color: #e6eefb;
}

.ui-modeless-panel[data-taskbar-style="classic"] .ui-modeless-titlebar-actions :deep([data-modeless-action]) {
  width: 26px;
  min-width: 0;
  height: 22px;
  min-height: 0;
  padding: 0;
  border-radius: 4px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  background: rgba(255, 255, 255, 0.08);
  font-size: 12px;
  line-height: 1;
}

.ui-modeless-panel[data-taskbar-style="classic"] .ui-modeless-titlebar-actions :deep([data-modeless-action]:hover),
.ui-modeless-panel[data-taskbar-style="classic"] .ui-modeless-titlebar-actions :deep([data-modeless-action]:focus-visible) {
  background: rgba(255, 255, 255, 0.2);
}

.ui-modeless-panel[data-taskbar-style="classic"] .ui-modeless-titlebar-actions :deep([data-modeless-action="close"]:hover) {
  border-color: transparent;
  background: var(--modeless-close-hover);
  color: #fff;
}

.is-minimized .ui-modeless-titlebar {
  border-bottom: none;
}

.ui-modeless-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg2-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ui-modeless-titlebar-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.ui-modeless-body {
  flex: 1;
  overflow: auto;
  padding: 12px 14px;
}

.ui-modeless-resize-handle {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 16px;
  height: 16px;
  cursor: nwse-resize;
}

.ui-modeless-panel.is-fullscreen {
  inset: 0;
  border: 0;
  border-radius: 0;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) var(--fg2-safe-left);
}

.ui-modeless-panel.is-fullscreen.is-minimized {
  top: auto;
}

.is-fullscreen .ui-modeless-titlebar {
  cursor: default;
}
</style>

