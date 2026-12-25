<template>
  <Teleport to="body">
    <div
      v-if="open"
      ref="overlayRef"
      class="ui-modal-overlay"
      :class="{ 'is-phone-full': phoneScreen }"
      :style="[{ zIndex: overlayZIndex }, phoneArea, overTab ? { bottom: `${modelessTaskbarHeight}px` } : undefined, paneShown ? undefined : HIDDEN_PANE_STYLE]"
      :inert="!paneShown || undefined"
      @mousedown="onOverlayMouseDown"
      @mouseup="onOverlayMouseUp"
    >
      <div
        ref="surfaceRef"
        class="ui-modal-surface"
        :class="[`ui-modal-surface--${size}`, surfaceClass]"
        :style="surfaceStyle"
        :data-modal-focus-scope="instanceId"
        :role="role"
        aria-modal="true"
        :aria-label="ariaLabelAttr"
        :aria-labelledby="ariaLabelledbyAttr"
        :aria-describedby="ariaDescribedbyAttr"
        tabindex="-1"
        @keydown="onSurfaceKeydown"
      >
        <slot name="header" :titleId="titleId" :descriptionId="descriptionId" />
        <div class="ui-modal-body">
          <slot :titleId="titleId" :descriptionId="descriptionId" />
        </div>
        <slot name="footer" :titleId="titleId" :descriptionId="descriptionId" />
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// Domain-free blocking overlay shell. Owns the overlay lifecycle only —
// backdrop, ESC, focus trap/return, scroll lock, z-index — and never any Git/AI/
// Project/Approval meaning. Feature dialogs compose this via slots; this T
// also builds ConfirmDialog/AlertDialog on top of it, and does not build Feature
// content itself.
//
// This never closes itself: ESC and a qualifying backdrop click only emit `close`, and
// the caller decides whether to actually flip `open`. That keeps "how does this modal
// close" answerable in one place instead of drifting per call site.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { allocateOverlayZIndex } from '../../core/overlay/zIndex'
import { captureFocusedElement, returnFocusTo } from '../../core/overlay/focusReturn'
import { lockBodyScroll, unlockBodyScroll } from '../../core/overlay/scrollLock'
import { isTopmostModal, nextModalInstanceId, popOpenModal, pushOpenModal } from '../../core/overlay/modalStack'
import { useDevice } from '../../core/device/device'
import { useVisibleArea } from '../../core/device/visibleArea'
import { popupZoom, zoomStyle } from '../../core/display/fontScale'
import { modelessTaskbarHeight } from '../../core/overlay/modelessRegistry'
import { currentPane, DESIGNER_PANE, HIDDEN_PANE_STYLE, isPaneShown, isWorkspaceBar, usePane } from '../../core/overlay/panes'

export type ModalSize = 'sm' | 'md' | 'lg' | 'xl'
export type ModalCloseReason = 'escape' | 'backdrop'

const props = withDefaults(
  defineProps<{
    open: boolean
    size?: ModalSize
    /** Optional visual scope for a feature dialog; overlay behavior stays shared. */
    surfaceClass?: string
    closeOnEscape?: boolean
    closeOnBackdrop?: boolean
    /** In a workspace tab beside the Designer, cover that tab only: the taskbar stays in use. No effect elsewhere. */
    tabOnly?: boolean
    /** On a phone, take the whole screen above the on-screen keyboard: the middle scrolls and the footer stays in view. No effect elsewhere. */
    phoneFull?: boolean
    /** `alertdialog` for AlertDialog; every other caller keeps `dialog`. */
    role?: 'dialog' | 'alertdialog'
    ariaLabel?: string
    ariaLabelledby?: string
    ariaDescribedby?: string
  }>(),
  {
    size: 'md',
    surfaceClass: undefined,
    closeOnEscape: true,
    closeOnBackdrop: false,
    tabOnly: false,
    phoneFull: false,
    role: 'dialog',
    ariaLabel: undefined,
    ariaLabelledby: undefined,
    ariaDescribedby: undefined,
  },
)

const emit = defineEmits<{ close: [reason: ModalCloseReason] }>()

const instanceId = nextModalInstanceId()
const titleId = `${instanceId}-title`
const descriptionId = `${instanceId}-description`

const overlayRef = ref<HTMLElement | null>(null)
const surfaceRef = ref<HTMLElement | null>(null)
const overlayZIndex = ref(0)
// The workspace tab the dialog belongs to (as ModelessShell). Over another tab it is neither drawn nor blocking: it leaves
// the modal stack, the scroll lock and the document's keys, and takes them back when its tab is shown.
const ownPane = usePane()
const pane = ref<string | null>(ownPane ?? currentPane.value)
const paneShown = computed(() => isPaneShown(pane.value))
const phoneScreen = computed(() => props.phoneFull && useDevice().isPhone.value)
const phoneArea = computed(() => {
  const area = phoneScreen.value ? useVisibleArea().value : null
  return area ? { top: `${area.top}px`, bottom: 'auto', height: `${area.height}px` } : undefined
})
const overTab = computed(() => props.tabOnly && !phoneScreen.value && ownPane !== null && ownPane !== DESIGNER_PANE)
// A real second counter tick, not `overlayZIndex + 1`: the latter only reserves a value
// one-above without ever telling the shared counter it was used, so the very next
// unrelated allocation (e.g. a ContextMenu opened from inside this modal)
// could land on that same "+1" value and tie with this surface instead of clearing it.
const surfaceZIndex = ref(0)
// Opened from the Designer, the dialog follows its overall font size zoom (1 elsewhere). It stays centred
// by the overlay (which is not zoomed); its height cap is divided by the zoom so it still fits the browser window.
const surfaceStyle = computed(() => {
  if (phoneScreen.value) return { zIndex: surfaceZIndex.value }
  if (overTab.value) return { zIndex: surfaceZIndex.value, maxHeight: `calc(100vh - ${48 + modelessTaskbarHeight.value}px)` }
  const zoom = popupZoom()
  const zoomed = zoomStyle(zoom)
  return 'zoom' in zoomed
    ? { zIndex: surfaceZIndex.value, ...zoomed, maxHeight: `calc((100vh - 48px) / ${zoom})` }
    : { zIndex: surfaceZIndex.value }
})

/* ───────────────────────────────── ARIA ─────────────────────────────────── */
// Detected rather than assumed: a caller that skips the header slot (or renders a
// title without this generated id) must not end up with aria-labelledby pointing at
// nothing, which is worse than no label at all.
const hasTitleEl = ref(false)
const hasDescriptionEl = ref(false)

function refreshAriaTargets(): void {
  const root = surfaceRef.value
  hasTitleEl.value = root != null && root.querySelector(`#${titleId}`) != null
  hasDescriptionEl.value = root != null && root.querySelector(`#${descriptionId}`) != null
}

const ariaLabelledbyAttr = computed(() => props.ariaLabelledby ?? (hasTitleEl.value ? titleId : undefined))
const ariaDescribedbyAttr = computed(() => props.ariaDescribedby ?? (hasDescriptionEl.value ? descriptionId : undefined))
const ariaLabelAttr = computed(() => (hasTitleEl.value ? undefined : props.ariaLabel))

/* ──────────────────────────────── focus ─────────────────────────────────── */

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'

function focusableElementsIn(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR))
}

let triggerElement: HTMLElement | null = null

function applyInitialFocus(): void {
  const root = surfaceRef.value
  if (root == null) return
  const explicit = root.querySelector<HTMLElement>('[data-modal-autofocus]')
  const target = explicit ?? focusableElementsIn(root)[0] ?? root
  try {
    target.focus()
  } catch {
    // Best effort; a focus failure must never break opening a modal.
  }
}

function onSurfaceKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Tab') return
  const root = surfaceRef.value
  if (root == null) return
  const focusables = focusableElementsIn(root)
  if (focusables.length === 0) {
    event.preventDefault()
    root.focus()
    return
  }
  const first = focusables[0]
  const last = focusables[focusables.length - 1]
  if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  }
}

/** Teleported child overlays are outside the modal surface in the DOM, so containment
 *  alone cannot identify them. They must explicitly carry the focus-scope id of the modal
 *  that opened them. A later, higher-z unrelated overlay (for example ToastHost) has no
 *  such ownership marker and therefore cannot bypass this blocking modal's focus trap. */
function isOwnedChildOverlay(node: Node): boolean {
  let el: HTMLElement | null = node instanceof HTMLElement ? node : node.parentElement
  while (el) {
    if (el.dataset.overlayFocusOwner === instanceId) return true
    el = el.parentElement
  }
  return false
}

/** Pulls focus back inside if it escapes the trap by any means other than Tab (e.g. a
 *  caller's own `.focus()` call on background content). Only the topmost modal in the
 *  open stack does this: with two modals open, a lower one's root never contains focus
 *  (it lives in the topmost one), so without this guard every open modal would fight to
 *  pull focus into itself and ping-pong forever. */
function onDocumentFocusIn(event: FocusEvent): void {
  if (!isTopmostModal(instanceId)) return
  const root = surfaceRef.value
  if (root == null) return
  const target = event.target
  if (target instanceof Node && root.contains(target)) return
  if (target instanceof Node && isOwnedChildOverlay(target)) return
  if (overTab.value && isWorkspaceBar(target)) return
  const fallback = focusableElementsIn(root)[0] ?? root
  try {
    fallback.focus()
  } catch {
    // Best effort.
  }
}

/* ──────────────────────────────── ESC ───────────────────────────────────── */

function onDocumentKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  if (!props.closeOnEscape) return
  // With two modals open, Escape must only close the topmost one — otherwise a single
  // press would emit `close` from every open ModalShell at once.
  if (!isTopmostModal(instanceId)) return
  emit('close', 'escape')
}

/* ─────────────────────────────── backdrop ───────────────────────────────── */
// Press and release must both land on the overlay itself — a text selection that
// starts inside the surface and is released over the backdrop must not close it.
let pressedOnOverlay = false

function onOverlayMouseDown(event: MouseEvent): void {
  pressedOnOverlay = event.target === overlayRef.value
}

function onOverlayMouseUp(event: MouseEvent): void {
  const pressed = pressedOnOverlay
  pressedOnOverlay = false
  if (!pressed) return
  if (event.target !== overlayRef.value) return
  if (!props.closeOnBackdrop) return
  emit('close', 'backdrop')
}

/* ──────────────────────────── open / close lifecycle ────────────────────── */
// Scroll lock is refcounted in core/overlay/scrollLock.ts (real module scope, see the
// import above): more than one ModalShell can be open at once (the earlier implementation "Support
// nesting"), and the lock must only lift once the last one closes, regardless of which
// one opened or closed first.

let listenersAttached = false

function attachListeners(): void {
  if (listenersAttached) return
  document.addEventListener('keydown', onDocumentKeydown)
  document.addEventListener('focusin', onDocumentFocusIn)
  listenersAttached = true
}

function detachListeners(): void {
  if (!listenersAttached) return
  document.removeEventListener('keydown', onDocumentKeydown)
  document.removeEventListener('focusin', onDocumentFocusIn)
  listenersAttached = false
}

let blocking = false

function block(): void {
  if (blocking) return
  blocking = true
  pushOpenModal(instanceId)
  lockBodyScroll()
  attachListeners()
}

function unblock(): void {
  if (!blocking) return
  blocking = false
  detachListeners()
  popOpenModal(instanceId)
  unlockBodyScroll()
}

watch(paneShown, (shown) => {
  if (!props.open) return
  if (!shown) { unblock(); return }
  block()
  void nextTick(applyInitialFocus)
})

watch(
  () => props.open,
  (isOpen, wasOpen) => {
    if (isOpen && !wasOpen) {
      triggerElement = captureFocusedElement()
      pane.value = ownPane ?? currentPane.value
      overlayZIndex.value = allocateOverlayZIndex()
      surfaceZIndex.value = allocateOverlayZIndex()
      if (paneShown.value) block()
      void nextTick(() => {
        refreshAriaTargets()
        if (paneShown.value) applyInitialFocus()
      })
    } else if (!isOpen && wasOpen) {
      unblock()
      if (paneShown.value) returnFocusTo(triggerElement)
      triggerElement = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  unblock()
})
</script>

<style scoped>
.ui-modal-overlay {
  position: fixed;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(4, 10, 18, 0.6);
}

.ui-modal-surface {
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 48px);
  width: 100%;
  overflow: auto;
  background: var(--fg2-panel);
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-overlay-radius);
  box-shadow: var(--fg2-overlay-shadow);
  outline: none;
}

.ui-modal-surface--sm {
  max-width: 400px;
}

.ui-modal-surface--md {
  max-width: 520px;
}

.ui-modal-surface--lg {
  max-width: 720px;
}

.ui-modal-surface--xl {
  max-width: min(1100px, 92vw);
}

.ui-modal-body {
  padding: 4px 24px;
  overflow: auto;
}

/* On a phone: edge to edge, and only the middle scrolls. */
.ui-modal-overlay.is-phone-full {
  padding: 0;
}

.ui-modal-overlay.is-phone-full .ui-modal-surface {
  box-sizing: border-box;
  max-width: none;
  height: 100%;
  max-height: none;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) var(--fg2-safe-left);
  overflow: hidden;
  border: 0;
  border-radius: 0;
}

.ui-modal-overlay.is-phone-full .ui-modal-body {
  flex: 1 1 auto;
  min-height: 0;
  padding: 4px 16px;
}

/* 16px text: iOS zooms the page into a smaller field. */
.is-phone-full .ui-modal-body :deep(select),
.is-phone-full .ui-modal-body :deep(textarea),
.is-phone-full .ui-modal-body :deep(input:not([type='checkbox']):not([type='radio'])) {
  min-height: 44px;
  font-size: 16px;
}

.is-phone-full .ui-modal-surface :deep(button) {
  min-height: 36px;
}
</style>
