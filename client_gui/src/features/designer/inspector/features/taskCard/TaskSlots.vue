<template>
  <!-- the work card's documents tab body (0035 v7 work.*): the instruction and report slot
       lines, built from the common slot list part. A thin container: taskCardModel decides the lines from
       the target; the document icon (or the line's name) opens a document in its window, ✎ straight in its
       editor. No server call of its own.
       (CH) — the lines are the card's documents (made when it was placed); the
       Instruction line is hidden when the card's settings omit the instruction (useTaskCard).
       a card the project's chat or a pull made has no document line: its reflection stands alone. -->
  <section class="inspector-task-card" data-test="inspector-task-card" :data-doc-type="target.docType ?? ''">
    <InspectorSlotList v-if="!target.sourceCard" :edit-refusal="refusals.update.value" :write-refusal="refusals.update.value ?? refusals.create.value" :decisions="documentDecisions" :slots="lines" :editable="!target.readOnly" @open="open" @edit="edit" @history="history" @action="action">
      <!-- a document line's [업로드][다운로드]. -->
      <template #io="{ docId }"><DocumentIoGroup :doc-id="docId"  :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, docId)" /></template>
    </InspectorSlotList>
    <!-- the card's third line, Commit reflection — View and Download only (its own part: ReflectionLine). -->
    <ReflectionLine v-if="reflectionShown" :target="target" :editable="!target.readOnly" :decision-layout="reflectionDecisionLayout" :alone="!!target.sourceCard" />
  </section>
</template>

<script setup lang="ts">
import { useCardDocumentDecisions } from '../../openDocument'
import { computed, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { cardDocumentContext, cardLineRow, DocumentIoGroup, openCardLineAction, openDocument, openDocumentHistory, useDocumentRefusals } from '../../openDocument'
import { inspectorCardNodeKey, type InspectorTarget } from '../../inspectorTarget'
import InspectorSlotList, { type InspectorSlotView, type SlotActionKey } from '../../parts/InspectorSlotList.vue'
import ReflectionLine from './ReflectionLine.vue'
import { taskCardSlots, type TaskSlot } from './taskCardModel'
import { useTaskCard } from './useTaskCard'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t, te } = useI18n()
// The server's refusals of editing the card's documents: ✎ and [작성] go off with the reason as their tooltip.
const refusals = useDocumentRefusals()

const host = inject(INSPECTOR_HOST, null)

const k = (key: string) => `gui.inspector.taskCard.${key}`

const { instructionOmitted } = useTaskCard(() => props.target)

/** The dot's wording: the common wording of a known value, the raw value otherwise. */
function stateLabel(state: NonNullable<TaskSlot['state']>): string {
  const key = `gui.designer.inspector.${state.key}`
  return te(key) ? t(key) : state.raw
}

function lineOf(slot: TaskSlot): InspectorSlotView {
  return {
    key: slot.key,
    kind: slot.kind,
    name: t(k(`slot.${slot.key}`)),
    // the kind's key travels with the line (see openCardLineAction).
    nameKey: k(`slot.${slot.key}`),
    id: slot.id,
    empty: slot.empty,
    emptyText: slot.emptyKey ? t(k(slot.emptyKey)) : null,
    state: slot.state ? { label: stateLabel(slot.state), tone: slot.state.tone } : null,
    focus: slot.focus,
    danger: slot.state?.tone === 'danger',
    open: slot.open,
    author: authorOf(slot.key),
    // No document [Write] · Empty · the history number · [AI call] of the card's own line.
    ...cardLineRow(props.target, slot, slot.key),
  }
}

/** the card line's author (the instruction line: instruction AI or a person), as the server sent it. */
function authorOf(key: string): string | null {
  return props.target.cardDocuments.find((line) => line.slot === key)?.author ?? null
}

/** the Commit reflection line belongs to a stored card (a document Node or a card not saved yet has no commits). */
const reflectionShown = computed(() => inspectorCardNodeKey(props.target) !== null)

const lines = computed(() => taskCardSlots(props.target, instructionOmitted.value).map(lineOf))

function open(line: InspectorSlotView) {
  if (line.id) openDocument(line.id, 'view', { card: cardDocumentContext(props.target, line.id, line.key) })
}

/** ✎: the same document window, straight in its editor. */
function edit(line: InspectorSlotView) {
  if (line.id) openDocument(line.id, 'edit', { card: cardDocumentContext(props.target, line.id, line.key) })
}

/** The history button: the document's review·rejection history window. */
function history(line: InspectorSlotView) {
  if (line.id) openDocumentHistory(line.id)
}

/**
 * a row action of a card line — [작성] opens the line's write window, [AI 호출] the
 * document's AI call window (openCardLineAction; the Canvas is read again after them).
 */
function action(line: InspectorSlotView, key: SlotActionKey) {
  openCardLineAction(props.target, line, key, host)
}

const documentDecisions = useCardDocumentDecisions(() => props.target)

/** the Commit reflection line keeps the button places of the lines above — with the approve / reject place when they carry it. */
const reflectionDecisionLayout = computed(() => lines.value.some((line) => documentDecisions.row(line.cardSlot ?? line.key ?? '', line.id).visible))
</script>

<style scoped>
.inspector-task-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
</style>
