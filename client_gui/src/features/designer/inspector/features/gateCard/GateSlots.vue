<template>
  <!-- live gate result and decisions; other card document lines are unchanged. -->
  <section v-if="lines.length" class="inspector-gate-card" data-test="inspector-gate-card" :data-shape="shape">
    <!-- the cards before this Confirm card that came through without passing their review. -->
    <GateExhaustedNotice v-if="shape === 'gate'" :cards="target.exhaustedUpstream ?? []" />
    <div v-if="shape === 'gate'" class="inspector-gate-result" data-test="gate-result" :aria-busy="decision.busy.value !== null">
      <strong>{{ t(k('slot.result')) }}</strong>
      <span v-if="!['before', 'confirmed'].includes(decision.result.value.key)" class="inspector-gate-result-value" :data-tone="decision.result.value.tone" :title="decision.result.value.description" :aria-label="[t(k(`result.${decision.result.value.key}`)), decision.result.value.description].filter(Boolean).join(' · ')" data-test="gate-result-value">
        <i aria-hidden="true" />{{ t(k(`result.${decision.result.value.key}`)) }}
      </span>
      <span v-if="decision.result.value.description" data-test="gate-result-description">{{ decision.result.value.description }}</span>
    </div>
    <div v-if="shape === 'gate' && decision.result.value.key === 'conflict_review'" class="inspector-gate-conflict" role="status" data-test="gate-conflict-line">
      <button type="button" class="inspector-gate-conflict-go" data-test="gate-conflict-open-git" @click="openGit">{{ t(k('conflict.open')) }}</button>
    </div>
    <GateSettingsSummary v-if="shape === 'gate'" :node="decision.settings.value" :decision="decision.receipt.value" :error-code="decision.errorCode.value" hide-target />
    <InspectorSlotList :edit-refusal="refusals.update.value" :write-refusal="refusals.update.value ?? refusals.create.value" :decisions="documentDecisions" v-if="shape !== 'gate'" :slots="lines" :editable="!target.readOnly" @open="open" @edit="edit" @history="history" @action="action">
      <!-- a document line's [업로드][다운로드]. -->
      <template #io="{ docId }"><DocumentIoGroup :doc-id="docId"  :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, docId)" /></template>
    </InspectorSlotList>
  </section>
</template>

<script setup lang="ts">
import { useCardDocumentDecisions } from '../../openDocument'
import { computed, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { cardDocumentContext, cardLineRow, DocumentIoGroup, openCardLineAction, openDocument, openDocumentHistory, useDocumentRefusals } from '../../openDocument'
import type { InspectorTarget } from '../../inspectorTarget'
import InspectorSlotList, { type InspectorSlotView, type SlotActionKey } from '../../parts/InspectorSlotList.vue'
import { gateCardShape, gateCardSlots, type GateSlot } from './gateCardModel'
import GateSettingsSummary from '@/features/gate/GateSettingsSummary.vue'
import GateExhaustedNotice from './GateExhaustedNotice.vue'
import { useGateDecision, type GateDecisionState } from './useGateDecision'
import { useGateCard } from './useGateCard'

const props = defineProps<{
  target: InspectorTarget
  state?: GateDecisionState
}>()

const { t, te } = useI18n()
// The server's refusals of editing the card's documents: ✎ and the row actions go off with the reason as their tooltip.
const refusals = useDocumentRefusals()

const host = inject(INSPECTOR_HOST, null)

const k = (key: string) => `gui.inspector.gateCard.${key}`

const shape = computed(() => gateCardShape(props.target))
const decision = props.state ?? useGateDecision(() => shape.value === 'gate' ? props.target : null)

const { instructionOmitted } = useGateCard(() => (shape.value === 'custom' ? props.target : null))

function stateLabel(state: NonNullable<GateSlot['state']>): string {
  const key = `gui.designer.inspector.${state.key}`
  return te(key) ? t(key) : state.raw
}

function lineOf(slot: GateSlot): InspectorSlotView {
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

const lines = computed(() => gateCardSlots(props.target, instructionOmitted.value).map(lineOf))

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
/** a conflict is worked on in the Git tab; this line only points there. */
function openGit() {
  host?.request({ kind: 'show-tool', tool: 'git' })
}

function action(line: InspectorSlotView, key: SlotActionKey) {
  openCardLineAction(props.target, line, key, host)
}

const documentDecisions = useCardDocumentDecisions(() => props.target)
</script>

<style scoped>
.inspector-gate-card {
  min-width: 0;
}
.inspector-gate-result { display: flex; align-items: center; flex-wrap: wrap; gap: 16px; min-height: 54px; box-sizing: border-box; border: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-line-strong, #28425c); border-radius: var(--fg2-theme-r, 9px); padding: 10px 14px; background: var(--fg2-theme-panel, #091a2b); font-size: 12px; }
.inspector-gate-result strong { min-width: 116px; color: var(--fg2-theme-text-2, #b8c8db); }
.inspector-gate-result-value { display: inline-flex; align-items: center; gap: 7px; color: var(--fg2-theme-muted, #8ea4bc); }
.inspector-gate-result-value i { width: 7px; height: 7px; border-radius: 50%; background: var(--fg2-theme-muted, #5c7491); }
.inspector-gate-result-value[data-tone="success"] i { background: var(--fg2-theme-ok, #19b68e); }
.inspector-gate-result-value[data-tone="danger"] i { background: var(--fg2-theme-danger, #e56b82); }
.inspector-gate-conflict { display: flex; align-items: center; gap: 10px; margin-top: 8px; padding: 7px 12px; border: 1px solid var(--fg2-theme-danger-line, #6b3a44); border-radius: 8px; background: var(--fg2-theme-danger-bg, #2a1219); color: var(--fg2-theme-danger, #f0a9b6); font-size: 12px; }
.inspector-gate-conflict-go { margin-left: auto; height: 26px; padding: 0 10px; border: 1px solid var(--fg2-theme-danger-line, #b4474f); border-radius: var(--fg2-theme-r, 6px); background: transparent; color: var(--fg2-theme-danger, #ffd0d7); font-size: var(--fg2-theme-fs-sub, 11.5px); font-weight: 700; cursor: pointer; }
.inspector-gate-archive { padding: 2px 8px; border: 1px solid var(--fg2-theme-ok-line, #28635b); border-radius: var(--fg2-theme-r, 5px); background: var(--fg2-theme-ok-bg, #163f37); color: var(--fg2-theme-ok, #88d8c2); font-size: 11px; }
</style>
