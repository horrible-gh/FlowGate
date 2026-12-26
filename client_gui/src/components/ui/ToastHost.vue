<template>
  <Teleport to="body">
    <div v-if="toasts.length" class="ui-toast-host" :class="`ui-toast-host--${placement}`" :style="[{ zIndex: hostZIndex, ...zoomStyle(popupZoom()) }, positionStyle]">
      <Toast
        v-for="item in toasts"
        :key="item.id"
        :tone="item.tone"
        :duration="item.duration"
        :dismiss-label="dismissLabel"
        @dismiss="emit('dismiss', item.id)"
      >
        {{ item.message }}<span v-if="item.actions?.length" class="ui-toast-actions"><button
          v-for="(action, index) in item.actions"
          :key="index"
          type="button"
          class="ui-toast-action"
          @click="action.run()"
        >{{ action.label }}</button></span>
      </Toast>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
// Domain-free stacking region for Toast (option B). Owns layout/position/
// stacking only. The caller owns the `toasts` array -- its own message queue, its own
// decision about when an item appears or disappears -- and this component never invents
// one of its own: no global event bus, no store, no server-driven notifications, no
// NotificationCenter integration ("Do not extend"). A `<div v-for>` in normal
// flex flow is the entire "stack without overlap" mechanism -- no absolute
// positioning per item, so two or a dozen toasts simply lay out one after another.
import { computed, ref, watch } from 'vue'
import Toast, { type ToastTone } from './Toast.vue'
import { allocateOverlayZIndex } from '../../core/overlay/zIndex'
import { currentPane, DESIGNER_PANE } from '../../core/overlay/panes'
// Shown over the Designer, the toasts follow its overall font size zoom (1 elsewhere).
import { popupPx, popupZoom, zoomStyle } from '../../core/display/fontScale'

export interface ToastHostAction {
  label: string
  run: () => void
}

export interface ToastHostItem {
  id: string | number
  message: string
  tone?: ToastTone
  duration?: number | null
  /** Buttons after the message. */
  actions?: readonly ToastHostAction[]
}

// bottom-right (default) keeps toasts off the app header; top sits right under the header, for
// screens that only ever show error toasts (such as AI management).
export type ToastHostPlacement = 'bottom-right' | 'top'

/** A place instead of `placement`, in viewport px: centred on `left`, `bottom` above the viewport's bottom edge. */
export interface ToastHostPosition {
  left: number
  bottom: number
  maxWidth: number
}

const props = withDefaults(
  defineProps<{ toasts: ToastHostItem[]; dismissLabel?: string; placement?: ToastHostPlacement; position?: ToastHostPosition | null }>(),
  {
    dismissLabel: 'Dismiss',
    placement: 'bottom-right',
    position: null,
  },
)
const emit = defineEmits<{ dismiss: [id: string | number] }>()

// Allocated from the same shared counter ModalShell/ModelessShell use (core/overlay/
// zIndex.ts), so a toast host still renders above whatever Modal/Modeless opened before
// it -- consistent with "Later windows appear on top" everywhere else in this overlay layer.
//
// A one-shot `computed` here would only ever allocate once: if a Modal opens *after*
// the host first appears, the Modal's z-index becomes higher and the host is stuck
// below it forever, since a dependency-free computed never re-runs. A length-growth
// check isn't enough either: the caller owns the queue, so a new toast can
// land in a same-length update -- an atomic replace (`[{id:1}]` -> `[{id:2}]`) or a
// same-tick push+shift on a max-size queue never changes `toasts.length`. So this
// tracks item identity instead: whenever the current id set contains an id that wasn't
// present before, a toast just became newly relevant and the host re-allocates -- the
// same "re-allocate on the event that makes this overlay relevant again" pattern
// ModalShell uses for `open` going false -> true.
const positionStyle = computed((): Record<string, string> => {
  const position = props.position
  if (!position) {
    // The workspace tabs beside the Designer have no header to stay under.
    const headless = currentPane.value !== null && currentPane.value !== DESIGNER_PANE
    return props.placement === 'top' && headless ? { top: '12px' } : {}
  }
  const zoom = popupZoom()
  return {
    left: popupPx(position.left, zoom),
    right: 'auto',
    bottom: popupPx(position.bottom, zoom),
    maxWidth: popupPx(position.maxWidth, zoom),
    transform: 'translateX(-50%)',
  }
})

const hostZIndex = ref(0)
let previousIds = new Set<string | number>()
watch(
  () => props.toasts.map((item) => item.id),
  (ids) => {
    if (ids.some((id) => !previousIds.has(id))) hostZIndex.value = allocateOverlayZIndex()
    previousIds = new Set(ids)
  },
  { immediate: true },
)
</script>

<style scoped>
.ui-toast-host {
  position: fixed;
  right: 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  pointer-events: none;
}

.ui-toast-host--bottom-right {
  /* Keeps toasts off the app header (title, user menu). */
  bottom: 20px;
}

.ui-toast-host--top {
  top: calc(var(--fg2-topbar-h, 84px) + 12px);
}

.ui-toast-host :deep(.ui-toast) {
  pointer-events: auto;
}

.ui-toast-actions {
  display: inline-flex;
  gap: 4px;
  margin-left: 8px;
  vertical-align: middle;
}

.ui-toast-action {
  position: relative;
  min-height: 24px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  font-weight: 700;
  text-decoration: underline;
  cursor: pointer;
}

.ui-toast-action::after {
  content: '';
  position: absolute;
  inset: -10px -2px;
}

.ui-toast-action:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}
</style>
