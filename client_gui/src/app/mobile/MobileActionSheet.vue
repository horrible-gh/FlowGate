<template>
  <Teleport to="body">
    <template v-if="open">
      <div v-if="!tablet" class="mas-backdrop" :style="{ zIndex: layer }" data-test="mobile-action-sheet-backdrop" @click="close(false)" />
      <div
        ref="panel"
        class="mas"
        :class="tablet ? 'is-attached' : 'is-sheet'"
        :style="panelStyle"
        role="menu"
        :aria-label="title || undefined"
        data-test="mobile-action-sheet"
      >
        <div v-if="title || meta" class="mas-head">
          <b v-if="title" class="mas-title">{{ title }}</b>
          <span v-if="meta" class="mas-meta">{{ meta }}</span>
        </div>
        <div class="mas-items">
          <template v-for="item in items" :key="item.key">
            <div v-if="item.kind === 'separator'" class="mas-separator" role="separator" />
            <button
              v-else
              type="button"
              role="menuitem"
              class="mas-item"
              :class="{ 'is-danger': item.danger }"
              :disabled="item.disabled"
              :data-test="`mobile-action-${item.key}`"
              @click="choose(item)"
            >
              <span v-if="item.icon" class="mas-icon" aria-hidden="true">{{ item.icon }}</span>
              <span class="mas-text">
                <span class="mas-label">{{ item.label }}</span>
                <small v-if="item.disabled && item.reason" class="mas-reason">{{ item.reason }}</small>
              </span>
            </button>
          </template>
          <button v-if="!tablet" type="button" class="mas-item mas-cancel" data-test="mobile-action-cancel" @click="close(false)">
            <span class="mas-label">{{ t('cancel') }}</span>
          </button>
        </div>
      </div>
    </template>
  </Teleport>
</template>

<script setup lang="ts">
// The ⋯ menu of the mobile screen: a sheet from the bottom on a phone, a 250px menu under the ⋯ on a tablet.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { allocateOverlayZIndex } from '@/core/overlay/zIndex'
import { MOBILE_TABLET_CHROME } from './mobileContext'
import { useMobileMessages } from './mobileMessages'

export interface MobileActionItem {
  kind: 'action'
  key: string
  label: string
  icon?: string
  disabled?: boolean
  /** Shown under a disabled item. */
  reason?: string
  danger?: boolean
}

export interface MobileActionSeparator {
  kind: 'separator'
  key: string
}

export type MobileActionEntry = MobileActionItem | MobileActionSeparator

const props = withDefaults(
  defineProps<{
    open: boolean
    items: readonly MobileActionEntry[]
    /** The ⋯ button: the tablet menu opens under it, and pressing it does not count as outside. */
    anchor?: HTMLElement | null
    title?: string
    /** The title line's text, e.g. a running Flow with a chat AI responding. */
    meta?: string
  }>(),
  { anchor: null, title: '', meta: '' },
)

const emit = defineEmits<{ 'update:open': [open: boolean]; select: [key: string] }>()

const t = useMobileMessages('action_sheet', {
  ko: { cancel: '취소' },
  en: { cancel: 'Cancel' },
  ja: { cancel: 'キャンセル' },
})

const MENU_WIDTH = 250
const GAP = 4
const EDGE = 8

const chrome = inject(MOBILE_TABLET_CHROME, null)
const tablet = computed(() => chrome?.visible === true)
const panel = ref<HTMLElement | null>(null)
const layer = ref(0)
const place = ref<{ left: number; top: number } | null>(null)

const panelStyle = computed(() => {
  if (!tablet.value) return { zIndex: layer.value + 1 }
  const at = place.value
  return at
    ? { zIndex: layer.value + 1, left: `${at.left}px`, top: `${at.top}px`, width: `${MENU_WIDTH}px` }
    : { zIndex: layer.value + 1, width: `${MENU_WIDTH}px`, visibility: 'hidden' as const }
})

function placeMenu(): void {
  const anchor = props.anchor
  if (!tablet.value || !anchor) return
  if (!anchor.isConnected) {
    close(false)
    return
  }
  const rect = anchor.getBoundingClientRect()
  const height = panel.value?.offsetHeight ?? 0
  const viewW = window.innerWidth
  const viewH = window.innerHeight
  const left = Math.min(Math.max(rect.right - MENU_WIDTH, EDGE), Math.max(viewW - MENU_WIDTH - EDGE, EDGE))
  const below = rect.bottom + GAP
  const above = rect.top - GAP - height
  const top = below + height > viewH - EDGE && above >= EDGE ? above : below
  place.value = { left, top }
}

function close(returnFocus: boolean): void {
  if (!props.open) return
  emit('update:open', false)
  if (returnFocus) props.anchor?.focus()
}

function choose(item: MobileActionItem): void {
  if (item.disabled) return
  close(false)
  emit('select', item.key)
}

function onPointerDown(event: PointerEvent): void {
  if (!tablet.value) return
  const target = event.target instanceof Node ? event.target : null
  if (target && (panel.value?.contains(target) || props.anchor?.contains(target))) return
  close(false)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  event.preventDefault()
  close(true)
}

function listen(on: boolean): void {
  if (on) {
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKeydown)
    window.addEventListener('resize', placeMenu)
    window.addEventListener('scroll', placeMenu, true)
    return
  }
  document.removeEventListener('pointerdown', onPointerDown, true)
  document.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', placeMenu)
  window.removeEventListener('scroll', placeMenu, true)
}

watch(
  () => props.open,
  async (open) => {
    listen(false)
    place.value = null
    if (!open) return
    layer.value = allocateOverlayZIndex()
    allocateOverlayZIndex()
    listen(true)
    await nextTick()
    placeMenu()
    await nextTick()
    if (!props.open) return
    panel.value?.querySelector<HTMLButtonElement>('.mas-item:not(:disabled)')?.focus({ preventScroll: true })
  },
  { immediate: true },
)

watch(tablet, () => {
  if (props.open) void nextTick(placeMenu)
})

onBeforeUnmount(() => listen(false))
</script>

<style scoped>
.mas-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(4, 10, 18, 0.6);
}

.mas {
  position: fixed;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--fg2-line-strong);
  background: var(--fg2-pop-surface);
  box-shadow: var(--fg2-pop-shadow);
  color: var(--fg2-text);
}

.mas.is-attached {
  border-radius: var(--fg2-control-radius-lg);
}

.mas.is-sheet {
  left: 0;
  right: 0;
  bottom: 0;
  max-height: 80vh;
  overflow: auto;
  padding: 8px 8px calc(8px + var(--fg2-safe-bottom));
  border-width: 1px 0 0;
  border-radius: var(--fg2-pop-radius) var(--fg2-pop-radius) 0 0;
}

.mas-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 12px 8px;
  border-bottom: 1px solid var(--fg2-line);
}

.mas-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mas-meta {
  font-size: var(--fg2-fs-sub);
  color: var(--fg2-text-2);
}

.mas-items {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mas-item {
  position: relative;
  width: 100%;
  min-height: 40px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 12px;
  border: 0;
  border-radius: var(--fg2-control-radius);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

/* 40px visible, 44px to touch (the 4px gaps between items). */
.mas-item::after {
  content: '';
  position: absolute;
  inset: -2px 0;
}

.mas-item.is-danger {
  color: var(--fg2-status-danger-fg);
}

.mas-icon {
  flex: none;
  width: 18px;
  text-align: center;
}

.mas-text {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mas-separator {
  height: 1px;
  margin: 0 8px;
  background: var(--fg2-line);
}

.mas-item:disabled {
  cursor: default;
}

.mas-item:disabled .mas-icon,
.mas-item:disabled .mas-label {
  opacity: var(--fg2-control-disabled-opacity-strong);
}

.mas-reason {
  font-size: var(--fg2-fs-xs);
  color: var(--fg2-text-3);
}

.mas-cancel {
  justify-content: center;
  margin-top: 4px;
  border: 1px solid var(--fg2-line-strong);
}

.mas-item:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
