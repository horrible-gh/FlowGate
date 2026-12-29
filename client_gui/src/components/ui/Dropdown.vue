<template>
  <span ref="triggerWrapRef" class="ui-dropdown-trigger">
    <slot name="trigger" :open="isOpen" :toggle="toggle" :trigger-attrs="triggerAttrs" />
  </span>
  <Teleport to="body">
    <div v-if="isOpen" ref="menuRef" class="ui-dropdown-menu" role="menu" :style="menuStyle" @keydown.esc="close">
      <slot :close="close" />
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// Domain-free menu shell: trigger + open/close + outside click + ESC +
// keyboard focus + a slot for menu item data. It never carries Project/Git/AI menu content
// itself — the caller supplies that through the default slot. The menu is
// teleported to <body> and positioned from the trigger's measured rect for the same
// clipping reasons as Tooltip.vue; Vue keeps this component's scope attribute on
// teleported nodes, so `<style scoped>` still applies after the menu moves under <body>.
//
// Stacking: every open() takes a fresh value from allocateOverlayZIndex()
// (core/overlay/zIndex.ts) and puts it on the menu as an inline z-index, so a menu opened
// inside a ModelessShell/ModalShell window (which allocate from the same counter) lands
// above that window instead of behind it. The stylesheet's `--fg2-overlay-z` stays only as
// the fallback when no inline value is present.
//
// Click ownership: the wrapper span never listens for click itself — that would double-fire
// alongside the caller's own `@click="toggle"` on the trigger slot's `toggle` (the click
// bubbles from the trigger element up through the wrapper). `toggle`/`open`/`close` are only
// ever invoked once, by whatever element the caller wires them to via the scoped trigger slot.
//
// Opened from the Designer, the menu follows its overall font size zoom (`popupZoom`, 1 elsewhere); its
// place is measured in viewport px and divided by that zoom (`popupPx`), so it still opens at the trigger.
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { allocateOverlayZIndex } from '../../core/overlay/zIndex'
import { popupPx, popupZoom, zoomStyle } from '../../core/display/fontScale'
import { closeWithPane } from '../../core/overlay/panes'

// `align` picks the trigger edge the menu shares: 'end' (default) lines up the right edges, so the menu grows to
// the left; 'start' lines up the left edges, so it grows to the right.
const props = withDefaults(defineProps<{ align?: 'start' | 'end' }>(), { align: 'end' })

const isOpen = ref(false)
const triggerWrapRef = ref<HTMLElement | null>(null)
const menuRef = ref<HTMLElement | null>(null)
// The trigger's measured place in viewport px (null before the first open).
const menuAnchor = ref<{ top: number; left: number } | null>(null)
const menuPosition = computed<Record<string, string>>(() => {
  const at = menuAnchor.value
  if (!at) return {}
  const zoom = popupZoom()
  return {
    position: 'fixed',
    top: popupPx(at.top, zoom),
    left: popupPx(at.left, zoom),
    ...(props.align === 'end' ? { transform: 'translateX(-100%)' } : {}),
    ...zoomStyle(zoom),
  }
})
// Allocated anew on every open(); null only before the first open.
const menuZIndex = ref<number | null>(null)
const menuStyle = computed<Record<string, string>>(() =>
  menuZIndex.value === null ? menuPosition.value : { ...menuPosition.value, zIndex: String(menuZIndex.value) },
)
const triggerAttrs = computed(() => ({
  'aria-haspopup': 'menu' as const,
  'aria-expanded': isOpen.value ? 'true' : 'false',
}))

function positionMenu() {
  const trigger = triggerWrapRef.value?.firstElementChild as HTMLElement | null
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  menuAnchor.value = { top: rect.bottom + 6 * popupZoom(), left: props.align === 'end' ? rect.right : rect.left }
}

function open() {
  menuZIndex.value = allocateOverlayZIndex()
  isOpen.value = true
  document.addEventListener('pointerdown', onDocPointerdown, true)
  document.addEventListener('keydown', onDocKeydown)
  positionMenu()
  nextTick(() => {
    const first = menuRef.value?.querySelector<HTMLElement>('[role="menuitem"], button, a, [tabindex]')
    first?.focus()
  })
}

function close() {
  if (!isOpen.value) return
  isOpen.value = false
  removeDocumentListeners()
  const trigger = triggerWrapRef.value?.querySelector<HTMLElement>('button, a, [tabindex]')
  trigger?.focus()
}

closeWithPane(close)

function toggle() {
  if (isOpen.value) close()
  else open()
}

function onDocPointerdown(event: PointerEvent) {
  if (!isOpen.value) return
  const target = event.target as Node
  if (triggerWrapRef.value?.contains(target)) return
  if (menuRef.value?.contains(target)) return
  close()
}

function onDocKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}

function removeDocumentListeners() {
  document.removeEventListener('pointerdown', onDocPointerdown, true)
  document.removeEventListener('keydown', onDocKeydown)
}

onBeforeUnmount(removeDocumentListeners)

defineExpose({ close, isOpen })
</script>

<style scoped>
.ui-dropdown-trigger {
  display: contents;
}

.ui-dropdown-menu {
  z-index: var(--fg2-overlay-z);
  min-width: 180px;
  padding: 6px;
  border-radius: var(--fg2-control-radius);
  border: 1px solid var(--fg2-line-strong);
  background: var(--fg2-control-surface-strong);
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.4);
}
</style>
