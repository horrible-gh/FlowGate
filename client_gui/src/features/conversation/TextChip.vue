<!-- @third-party Lucide `file-text` outline: https://github.com/lucide-icons/lucide; ISC (including upstream inherited notices). Full text: third_party/licenses/lucide-LICENSE.txt at repository root. -->
<template>
  <!-- a pasted long text as a file: its first line and size; pressing it opens the full text. In the composer it is taller
       and has its state, the way back into the input and ✕; on a sent message it only opens. -->
  <div class="txt-chip" :class="{ 'is-sent': !status, 'is-bad': bad }" data-test="text-chip" :data-status="status ?? 'sent'">
    <button type="button" class="txt-chip-open" data-test="text-chip-open" :aria-label="t('gui.conversation.text.open', { head: text.head })" @click="viewing = true">
      <span class="txt-chip-icon" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" /><path d="M14 2v4a2 2 0 0 0 2 2h4M8 13h8M8 17h8M8 9h2" />
        </svg>
      </span>
      <span class="txt-chip-label">
        <span class="txt-chip-head">{{ text.head }}</span>
        <span class="txt-chip-size" data-test="text-chip-size">{{ status === 'failed' ? t('gui.conversation.text.failed') : status === 'big' ? t('gui.conversation.text.too_large') : size }}</span>
      </span>
    </button>
    <span v-if="status === 'making'" class="txt-chip-state" role="status" data-test="text-chip-making">
      <span class="txt-chip-ring" aria-hidden="true"></span>{{ t('gui.conversation.text.making') }}
    </span>
    <button v-else-if="status === 'failed'" type="button" class="txt-chip-act" data-test="text-chip-retry" @click="emit('retry')">{{ t('gui.conversation.text.retry') }}</button>
    <button v-else-if="status === 'ready'" type="button" class="txt-chip-act" data-test="text-chip-expand" @click="emit('expand')">{{ t('gui.conversation.text.expand') }}</button>
    <button v-if="status" type="button" class="txt-chip-remove" data-test="text-chip-remove" :title="t('gui.conversation.text.remove')" :aria-label="t('gui.conversation.text.remove')" @click="emit('remove')">✕</button>
    <TextViewer v-if="viewing" :head="text.head" :size="size" :read="read" @close="viewing = false" />
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import TextViewer from './TextViewer.vue'
import type { ComposerTextStatus } from './composerTexts'
import type { TurnText } from './types'

const props = defineProps<{
  text: Pick<TurnText, 'head' | 'chars' | 'lines'>
  /** The composer's state of the file; absent on a sent message. */
  status?: ComposerTextStatus
  /** Gives the full text (asked when the chip is opened). */
  read: () => Promise<string>
}>()

const emit = defineEmits<{ remove: []; retry: []; expand: [] }>()

const { t, locale } = useI18n()
const viewing = ref(false)
const bad = computed(() => props.status === 'failed' || props.status === 'big')
const size = computed(() => t('gui.conversation.text.size', {
  chars: props.text.chars.toLocaleString(locale.value), lines: props.text.lines.toLocaleString(locale.value) }))
</script>

<style scoped>
.txt-chip {
  position: relative;
  box-sizing: border-box;
  width: 236px;
  max-width: 100%;
  height: 72px;
  display: flex;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  overflow: hidden;
}

.txt-chip.is-sent {
  height: 52px;
}

.txt-chip:hover {
  border-color: var(--fg2-muted-2);
}

.txt-chip.is-bad {
  border-color: var(--fg2-status-danger-border);
}

.txt-chip-open {
  flex: 1;
  min-width: 0;
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr);
  gap: 0 9px;
  align-items: start;
  padding: 8px 26px 8px 9px;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.is-sent .txt-chip-open {
  padding-right: 9px;
}

.txt-chip-icon {
  width: 32px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 6px;
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
}

.is-bad .txt-chip-icon {
  background: var(--fg2-status-danger-bg);
  color: var(--fg2-status-danger-fg);
}

.txt-chip-head,
.txt-chip-size {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 17px;
}

.txt-chip-head {
  font-size: 12px;
  font-weight: 700;
}

.txt-chip-size {
  color: var(--fg2-muted);
  font-size: 11px;
}

.is-bad .txt-chip-size {
  color: var(--fg2-status-danger-fg);
}

.txt-chip-act,
.txt-chip-state {
  position: absolute;
  left: 50px;
  bottom: 6px;
  font-size: 11px;
  line-height: 16px;
}

.txt-chip-act {
  padding: 0;
  border: 0;
  background: none;
  color: var(--fg2-status-info-fg);
  cursor: pointer;
}

.txt-chip-act:hover {
  text-decoration: underline;
}

.txt-chip-state {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--fg2-muted);
}

.txt-chip-ring {
  width: 9px;
  height: 9px;
  box-sizing: border-box;
  border: 2px solid var(--fg2-line-strong);
  border-top-color: var(--fg2-muted);
  border-radius: 50%;
  animation: txt-chip-spin 0.8s linear infinite;
}

@keyframes txt-chip-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .txt-chip-ring {
    animation: none;
  }
}

.txt-chip-remove {
  position: absolute;
  top: 3px;
  right: 3px;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 50%;
  background: var(--fg2-panel);
  color: var(--fg2-text);
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
}

.txt-chip button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.txt-chip .txt-chip-open:focus-visible {
  outline-offset: -2px;
}
</style>
