<template>
  <!-- the header ✎ Memo of a Graph card: opens a new card memo window (what the
       documents tab's memo [+] did). A card not stored yet, or a read-only view, keeps the button disabled with the
       reason as its tooltip.
       the memo windows are not drawn here (the header goes with the selection) but by the Frame's
       windows host (CardMemoWindows), so a selection change or a click elsewhere never closes them. -->
  <button
    type="button"
    class="inspector-card-memo-button"
    :disabled="reason !== null"
    :title="reason ?? t(k('add'))"
    :aria-label="reason ?? t(k('add'))"
    data-test="designer-inspector-memo"
    :aria-expanded="target.nodeType === 'gate' ? gateMemoPanel(target).open : undefined"
    @click="openNew"
  >✎ <span class="inspector-card-memo-button-label">{{ t(k('label')) }}</span></button>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { InspectorTarget } from '../../inspectorTarget'
import { cardMemoLockedReason } from './cardMemoModel'
import { openCardMemoWindow } from './useCardMemoWindows'
import { gateMemoPanel } from './useGateMemo'
import { cardMemoCardOf } from './useCardMemo'
import { useDocumentRefusals } from '../../openDocument'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.cardMemo.${key}`

const card = computed(() => cardMemoCardOf(props.target))
// A new memo is a new document line: the server's `project.document.create` refusal turns the button off with its sentence.
const refusals = useDocumentRefusals()

/** Why a new memo cannot be written here, or null. */
const reason = computed(() => {
  if (!card.value) return t(k('unsaved'))
  const locked = cardMemoLockedReason(props.target)
  if (locked) return t(k(locked))
  return refusals.create.value
})

function openNew() {
  if (!card.value || reason.value !== null) return
  if (props.target.nodeType === 'gate') gateMemoPanel(props.target).open = !gateMemoPanel(props.target).open
  else openCardMemoWindow(card.value, null)
}
</script>

<style scoped>
/* Drawn as the Frame's ✎ Note (InspectorHeader `.inspector-header-memo`, v7 `.hd-memo`). */
.inspector-card-memo-button {
  flex: 0 0 auto;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-theme-r, 6px);
  background: transparent;
  color: var(--fg2-theme-text-2, #c3d3e3);
  font: inherit;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
}

.inspector-card-memo-button:hover:not(:disabled) {
  border-color: var(--fg2-field-line, #3b6ea8);
  background: var(--fg2-hover, #15345a);
  color: var(--fg2-theme-text, #fff);
}

.inspector-card-memo-button:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.inspector-card-memo-button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

/* 264px Inspector: the label folds to its glyph (as the Frame's ✎ Note). */
@container (max-width: 420px) {
  .inspector-card-memo-button-label {
    display: none;
  }

  .inspector-card-memo-button {
    padding: 0 6px;
  }
}
</style>
