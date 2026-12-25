<template>
  <!-- the card's memos in its documents tab (O3 the earlier implementation; v0.2 memos, not the v0.1 M
       document). A stored card only.
       (CH) — no section head: each memo is one line of the same card as the document lines
       above it (InspectorSlotRow: Note · [AI Reference] · title · buttons), in written order, with the buttons of a document
       line — the document icon opens the memo to read (the name too), ✎ opens its form — and the trash icon, which
       deletes it after one confirm. A new memo is written from the header ✎ Note (CardMemoButton). -->
  <section v-if="card && (memos.length || status === 'error')" class="inspector-card-memo" data-test="card-memo" :data-node="card.nodeKey" :data-status="status">
    <p v-if="status === 'error'" class="inspector-card-memo-note" data-test="card-memo-read-error">
      <span>{{ readFailure ? failureText(readFailure) : t(k('failure.other')) }}</span>
      <Button size="sm" variant="secondary" data-test="card-memo-retry" @click="reload">{{ t(k('retry')) }}</Button>
    </p>
    <template v-else>
      <p v-if="removeFailure" class="inspector-card-memo-note" data-test="card-memo-remove-failure">{{ failureText(removeFailure) }}</p>
      <div class="inspector-card-memo-list" data-test="card-memo-list">
        <InspectorSlotRow
          v-for="memo in memos"
          :key="memo.memoId"
          class="inspector-card-memo-item"
          :class="{ 'has-ai-ref': memo.aiRef }"
          :name="t(k('label'))"
          :openable="true"
          :state="memo.aiRef ? { label: t(k('ai_ref_on')), tone: 'info' } : null"
          :summary="cardMemoTitlePreview(memo.title)"
          :summary-title="memo.title"
          :test-ids="{ state: 'card-memo-ai-ref', summary: 'card-memo-title' }"
          data-test="card-memo-item"
          :data-memo="memo.memoId"
          @open="open(memo)"
        >
          <InspectorOpenButton data-test="card-memo-open" @click="open(memo)" />
          <IconButton
            :label="t('gui.designer.inspector.slot.edit')"
            :title="lockText ?? t('gui.designer.inspector.slot.edit')"
            variant="secondary"
            size="sm"
            :disabled="lockText !== null"
            data-test="card-memo-edit"
            @click="edit(memo)"
          >✎</IconButton>
          <IconButton
            :label="t(k('delete'))"
            :title="removeText ?? t(k('delete'))"
            variant="secondary"
            size="sm"
            class="inspector-card-memo-delete"
            :disabled="removeText !== null || removing === memo.memoId"
            data-test="card-memo-remove"
            @click="removeAsked = memo"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
              <path d="M5 7h14M9.5 7V4.5h5V7M7 7l1 13h8l1-13" />
            </svg>
          </IconButton>
        </InspectorSlotRow>
      </div>
    </template>
    <ConfirmDialog
      :open="removeAsked !== null"
      :title="t(k('delete_confirm'))"
      :message="removeAsked?.title ?? ''"
      :confirm-label="t(k('delete'))"
      :cancel-label="t(k('cancel'))"
      danger
      icon="trash"
      @confirm="confirmRemove"
      @cancel="removeAsked = null"
    />
  </section>
</template>

<script setup lang="ts">
// display of the card memos (useCardMemo reads and deletes; the windows are useCardMemoWindows').
import { computed, ref, shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../../components/ui/Button.vue'
import ConfirmDialog from '../../../../../components/ui/ConfirmDialog.vue'
import IconButton from '../../../../../components/ui/IconButton.vue'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import InspectorSlotRow from '../../parts/InspectorSlotRow.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { cardMemoTitlePreview, type CardMemoFacts, type CardMemoFailure } from './cardMemoModel'
import { closeCardMemoWindowsOf, openCardMemoWindow } from './useCardMemoWindows'
import { useCardMemo } from './useCardMemo'
import { useDocumentRefusals } from '../../openDocument'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t } = useI18n()
const k = (key: string) => `gui.inspector.cardMemo.${key}`

const { card, memos, status, readFailure, lockedReason, reload, remove } = useCardMemo(() => props.target)

const refusals = useDocumentRefusals()
/**
 * Why ✎ and the trash icon cannot be used here, or null: the view is read only, or the server refuses changing the
 * card's documents (its own sentence) — a memo follows the document permissions, so a person who may not edit
 * (update) or delete (delete) is refused here with the server's reason.
 */
const lockText = computed(() => {
  if (lockedReason.value === 'locked.permission') return refusals.update.value ?? t(k(lockedReason.value))
  return lockedReason.value ? t(k(lockedReason.value)) : null
})
/** Why the trash icon alone is off: the server's refusal of `project.document.delete`, when ✎ is not locked. */
const removeText = computed(() => lockText.value ?? refusals.remove.value)

/** The memo whose delete waits for the confirm, the one being deleted, and the last refusal. */
const removeAsked = shallowRef<CardMemoFacts | null>(null)
const removing = ref<string | null>(null)
const removeFailure = shallowRef<CardMemoFailure | null>(null)

function failureText(failure: CardMemoFailure): string {
  const words = t(k(`failure.${failure.key}`))
  return failure.message ? `${words} — ${failure.message}` : words
}

function open(memo: CardMemoFacts): void {
  if (card.value) openCardMemoWindow(card.value, memo)
}

function edit(memo: CardMemoFacts): void {
  if (card.value && !lockText.value) openCardMemoWindow(card.value, memo, true)
}

async function confirmRemove(): Promise<void> {
  const memo = removeAsked.value
  const current = card.value
  removeAsked.value = null
  if (!memo || !current || removeText.value) return
  removing.value = memo.memoId
  removeFailure.value = null
  const answer = await remove(current, memo.memoId)
  removing.value = null
  // A memo already gone elsewhere is gone all the same.
  if (answer.ok || answer.failure.key === 'memo_not_found') closeCardMemoWindowsOf(current, memo.memoId)
  else removeFailure.value = answer.failure
}
</script>

<style scoped>
.inspector-card-memo {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.inspector-card-memo-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  container-type: inline-size;
}

/* Let the preview give up space before the fixed action icons, even for an unbroken title.
   InspectorSlotRow already ellipsises its summary; this removes its min-content track floor for memos. */
.inspector-card-memo .inspector-card-memo-item {
  grid-template-columns: var(--slot-name-width) minmax(0, 1fr) max-content;
}

/* A narrow list (360px or less) with the [AI 참조] badge: name, badge and the icons would leave the title no room at
   all (236px list: the badge and its gap took the whole value column, so neither the title nor its … was drawn).
   The icons stay at the right of the first row; the title goes to a second row under them, over the whole width of
   the line, where its 30-character preview and the … are drawn (CSS ellipsis only beyond the line's width). */
@container (max-width: 360px) {
  .inspector-card-memo .inspector-card-memo-item.has-ai-ref {
    grid-template-columns: var(--slot-name-width) minmax(0, 1fr) max-content;
    row-gap: 2px;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-value) {
    display: contents;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-name),
  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-state),
  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-buttons) {
    grid-row: 1;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-name) {
    grid-column: 1;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-state) {
    grid-column: 2;
    justify-self: start;
    align-self: center;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-buttons) {
    grid-column: 3;
  }

  .inspector-card-memo-item.has-ai-ref :deep(.inspector-slot-summary) {
    grid-row: 2;
    grid-column: 1 / -1;
    width: auto;
    min-width: 0;
    overflow: hidden;
    line-height: 16px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.inspector-card-memo-note {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: var(--fg2-status-danger-fg);
  font-size: 12px;
}

.inspector-card-memo-delete :deep(svg) {
  width: 15px;
  height: 15px;
}

.inspector-card-memo-delete:hover:not(:disabled) {
  color: var(--fg2-theme-danger, #ff9eae);
}
</style>
