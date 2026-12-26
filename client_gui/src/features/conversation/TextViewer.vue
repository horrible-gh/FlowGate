<template>
  <!-- the full text of a pasted file (a modal, closed with Esc, the backdrop or ✕), like the image viewer. -->
  <Teleport to="body">
    <div
      ref="dialogEl"
      class="txt-view"
      :style="{ zIndex }"
      data-test="text-viewer"
      role="dialog"
      aria-modal="true"
      :aria-label="t('gui.conversation.text.viewer')"
      @pointerdown="backdropPress = $event.target === $event.currentTarget"
      @click.self="backdropPress && emit('close')"
    >
      <div class="txt-view-window">
        <header class="txt-view-top">
          <div class="txt-view-title">
            <span class="txt-view-head">{{ head }}</span>
            <span class="txt-view-size">{{ size }}</span>
          </div>
          <button ref="closeEl" type="button" class="txt-view-close" data-test="text-viewer-close" :aria-label="t('gui.conversation.close')" @click="emit('close')">✕</button>
        </header>
        <pre ref="bodyEl" class="txt-view-body" data-test="text-viewer-body" tabindex="0" :aria-busy="text === null && !failed">{{ failed ? t('gui.conversation.image.load_failed') : text ?? '…' }}</pre>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { allocateOverlayZIndex } from '@/core/overlay/zIndex'

const props = defineProps<{ head: string; size: string; read: () => Promise<string> }>()
const emit = defineEmits<{ close: [] }>()

const { t } = useI18n()
const text = ref<string | null>(null)
const failed = ref(false)
const dialogEl = ref<HTMLElement | null>(null)
const closeEl = ref<HTMLButtonElement | null>(null)
const bodyEl = ref<HTMLElement | null>(null)
const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
const zIndex = allocateOverlayZIndex()
// Selecting text may end on the backdrop: only a press that starts there closes the window.
const backdropPress = ref(false)

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.stopPropagation()
    emit('close')
  } else if (event.key === 'Tab') {
    // Tab stays inside the window: the close button and the text (scrolled with the arrow keys).
    event.preventDefault()
    const next = document.activeElement === closeEl.value ? bodyEl.value : closeEl.value
    next?.focus()
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKey, true)
  void nextTick(() => closeEl.value?.focus())
  props.read().then((full) => { text.value = full }, () => { failed.value = true })
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKey, true)
  void nextTick(() => opener?.focus?.())
})
</script>

<style scoped>
.txt-view {
  position: fixed;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 14px;
  background: rgba(2, 6, 12, 0.68);
}

.txt-view-window {
  box-sizing: border-box;
  width: min(760px, 100%);
  max-height: calc(100vh - 28px);
  display: flex;
  flex-direction: column;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 12px;
  background: var(--fg2-panel);
  color: var(--fg2-text);
  box-shadow: 0 24px 64px rgba(2, 6, 12, 0.55);
  overflow: hidden;
}

.txt-view-top {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 11px;
  border-bottom: 1px solid var(--fg2-line-strong);
}

.txt-view-title {
  flex: 1;
  min-width: 0;
}

.txt-view-head,
.txt-view-size {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 17px;
}

.txt-view-head {
  font-size: 12px;
  font-weight: 700;
}

.txt-view-size {
  color: var(--fg2-muted);
  font-size: 11px;
}

.txt-view-close {
  width: 28px;
  height: 28px;
  padding: 0;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 7px;
  background: none;
  color: var(--fg2-text);
  cursor: pointer;
}

.txt-view-body {
  margin: 0;
  padding: 10px 12px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font: 12px/1.5 ui-monospace, Consolas, 'Noto Sans Mono CJK KR', monospace;
}

.txt-view-close:focus-visible,
.txt-view-body:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
