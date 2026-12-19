<template>
  <section class="inspector-test-spec" data-test="inspector-test-spec" :data-status="card?.test.status.value" :data-form="form">
    <InspectorPaneState v-if="card?.test.status.value === 'loading' && !view" state="loading" />
    <InspectorPaneState v-if="card?.test.errorKey.value" state="error" :message="t(k(card.test.errorKey.value))" retryable @retry="card?.reload()" />
    <!-- the work card's two lines: the Instruction and the Scenario. No report line (the report is gone from the test card).
         The Instruction line has the work card's document buttons; its approval waits on the server (the brief has none). -->
    <div class="test-card-lines" data-test="inspector-slot-list">
      <InspectorSlotRow v-if="brief.shown" :name="t(k('slot.brief'))" :id="brief.id" :class="{ 'is-empty': !brief.written }" data-slot="brief" :data-doc="brief.id ?? undefined" :openable="brief.written" @open="openBrief">
        <template #summary>
          <InspectorStatusChip :label="brief.written ? t(k('card.written')) : t(k('empty.blank'))" :tone="brief.written ? 'success' : 'neutral'" data-test="test-card-brief-state" :data-state="brief.written ? 'written' : 'blank'" />
        </template>
        <!-- the work card's instruction line: [업로드][다운로드] | history · document · ✎ (the server keeps no approval of the brief). -->
        <template v-if="brief.id" #io><DocumentIoGroup :doc-id="brief.id" :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, brief.id, TEST_BRIEF_SLOT)" /></template>
        <InspectorHistoryButton v-if="brief.id" data-test="test-card-brief-history" @click="briefHistory" />
        <InspectorOpenButton v-if="brief.written" :title="t(k('open_hint'))" data-test="test-card-brief-open" @click="openBrief" />
        <IconButton :label="t('gui.designer.inspector.slot.edit')" :title="refusals.update.value ?? t('gui.designer.inspector.slot.edit')" variant="secondary" size="sm" :disabled="!brief.editable" data-test="test-card-brief-edit" :data-refused="refusals.update.value !== null ? 'true' : undefined" @click="editBrief">✎</IconButton>
      </InspectorSlotRow>
      <InspectorSlotRow v-if="scenario" :name="t(k('slot.scenario'))" :id="scenario.id" :decision-layout="decision.visible" :class="{ 'is-empty': scenario.blank }" data-slot="scenario" :data-doc="scenario.id" :openable="canOpen('scenario')" @open="openWindow('scenario')">
        <template #summary>
          <InspectorStatusChip :label="decisionLabel" :tone="decisionTone" data-test="test-card-scenario-state" />
        </template>
        <!-- [다운로드] keeps its place and is not shown yet. -->
        <template v-if="scenario.id" #io><span class="test-card-io-hidden" aria-hidden="true" data-test="test-card-scenario-download"><DocumentIoGroup :doc-id="scenario.id" :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, scenario.id)" upload-hidden /></span></template>
        <InspectorOpenButton :disabled="!canOpen('scenario')" :title="openReason('scenario')" data-test="test-card-scenario-open" @click="openWindow('scenario')" />
        <!-- [✓ 승인] / [✕ 취소]: the work card's line decision; a scenario without cases cannot be approved. -->
        <InspectorDocumentDecision v-if="decision.visible" :name="t(k('slot.scenario'))"
          :action="decision.action" :disabled="decision.disabled" :reason="decision.reason" @click="decide" />
      </InspectorSlotRow>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed, inject, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../../../../components/ui/IconButton.vue'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { useCardDocumentDecisions } from '../../openDocument'
import InspectorDocumentDecision from '../../parts/InspectorDocumentDecision.vue'
import InspectorSlotRow from '../../parts/InspectorSlotRow.vue'
import InspectorStatusChip from '../../../../../components/inspector/InspectorStatusChip.vue'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import InspectorHistoryButton from '../../parts/InspectorHistoryButton.vue'
import { TEST_BRIEF_SLOT } from '../../../center/graph/testCardLines'
import InspectorPaneState from '../../../../../components/inspector/InspectorPaneState.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { cardDocumentContext, DocumentIoGroup, openDocumentHistory, useDocumentRefusals } from '../../openDocument'
import { editTestBrief, openTestBrief, testBriefLine } from './testBrief'
import { readScenarioCaseCount, testBriefSettingOmitted, scenarioCaseCounts, scenarioCountKey, type TestCardWindowKind } from './testCardSession'
import { testCardPresentation, type TestSpecSlotTone } from './testSpecModel'
import { useTestCard } from './useTestCard'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
// ✎ (the instruction's editor window) is a document change — the server's refusal of
// `project.document.update` turns it off with its sentence.
const refusals = useDocumentRefusals()
const decisions = useCardDocumentDecisions(() => props.target)
const k = (key: string) => `gui.inspector.testSpec.${key}`
const card = useTestCard(() => props.target)
const host = inject(INSPECTOR_HOST, null)
const view = computed(() => card.value?.view.value ?? null)
// the scenario API's case count of the card (null: no scenario yet, a card of the document era keeps the document's cases).
watch(() => scenarioCountKey(props.target), () => { void readScenarioCaseCount(props.target) }, { immediate: true })
const scenarioCases = computed(() => scenarioCaseCounts.get(scenarioCountKey(props.target)))
const stage = computed(() => card.value?.presentation.value ?? testCardPresentation(null))
const form = computed(() => card.value?.test.form.value ?? 'none')
function canOpen(kind: TestCardWindowKind) {
  return !!card.value && card.value.openReason(kind) === null
}
function openReason(kind: TestCardWindowKind) {
  return t(k(canOpen(kind) ? 'open_hint' : card.value?.openReason(kind) ?? 'reason.busy'))
}
function openWindow(kind: TestCardWindowKind) {
  if (!canOpen(kind)) return
  card.value?.openWindow(kind)
}
// the short Instruction (slot `brief`) above the scenario: no line when omitted in settings; used, Empty until it
// has text. ✎ writes it (no approval, no review).
// ✎ is a document change — the server's refusal of `project.document.update` turns it off, its sentence is
// the button's tooltip, and a press opens no window (editTestBrief returns early while `editable` is false).
const brief = computed(() => {
  const line = testBriefLine(props.target, testBriefSettingOmitted(card.value))
  return { ...line, editable: line.editable && refusals.update.value === null }
})
function openBrief() { openTestBrief(props.target, brief.value) }
/** The history button: the brief's review·rejection history window, as on the work card's instruction line. */
function briefHistory() { if (brief.value.id) openDocumentHistory(brief.value.id) }
function editBrief() { editTestBrief(props.target, brief.value, t(k('slot.brief')), host) }
interface ScenarioLine { id: string | null; blank: boolean; label: string; tone: TestSpecSlotTone }
/** The scenario line under the Instruction: the TS document (it also holds what was the instruction; that text is not shown). */
const scenario = computed<ScenarioLine | null>(() => {
  const v = view.value, state = stage.value, writing = card.value?.writing.value
  const own = (slot: string) => props.target.cardDocuments.find((line) => line.slot === slot)
  const id = v?.tsDocId ?? own('scenario')?.docId ?? own('instruction')?.docId ?? (props.target.docType === 'TS' ? props.target.docId : null)
  const has = state.hasScenario || (scenarioCases.value ?? 0) > 0
  return { id, blank: !has, label: t(k(writing ? 'card.writing' : has ? 'card.written' : 'stage.waiting')), tone: writing ? 'running' : has ? 'success' : 'neutral' }
})
/**
 * The card's document decision slot of the scenario — where the server keeps the TS, not a screen name: `scenario` once
 * the decision read names that slot; until then (a server that still keeps the TS in the instruction slot) `instruction`.
 */
const decisionSlot = computed(() => (decisions.resource.data.value?.documents?.scenario ? 'scenario' : 'instruction'))
/** The cases the scenario window lists (0 cases → the scenario cannot be approved). */
const caseCount = computed(() => typeof scenarioCases.value === 'number' ? scenarioCases.value : (stage.value.hasScenario ? card.value?.cases?.value?.length ?? 0 : 0))
/** The work card's line decision ([✓ 승인] ↔ [✕ 취소]); a scenario without cases cannot be approved (✓ off, "no cases" tooltip). */
const decision = computed(() => {
  const row = decisions.row(decisionSlot.value, scenario.value?.id ?? null)
  return row.action === 'approve' && caseCount.value === 0 ? { ...row, reason: 'no_cases', disabled: true } : row
})
function decide() { const row = decision.value; if (row.visible && !row.disabled) void decisions.decide(decisionSlot.value, scenario.value?.id ?? null) }
const decisionLabel = computed(() => {
  const row = decisions.row(decisionSlot.value, scenario.value?.id ?? null)
  return row.authoritative && row.state ? t(`gui.designer.inspector.review_status.${row.state === 'wf_done' ? 'approved' : row.state}`) : scenario.value?.label ?? ''
})
const decisionTone = computed<TestSpecSlotTone>(() => {
  const row = decisions.row(decisionSlot.value, scenario.value?.id ?? null), tone = scenario.value?.tone ?? 'neutral'
  if (!row.authoritative) return tone
  return row.state === 'approved' || row.state === 'wf_done' ? 'success'
    : row.state === 'rejected' ? 'danger' : row.state === 'pending_review' ? 'warning' : tone
})
</script>
<style scoped>
.inspector-test-spec, .test-card-lines { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
/* a button kept in its place and not shown yet: it takes its room, is not drawn and cannot be reached. */
.test-card-io-hidden { display: inline-flex; visibility: hidden; }
</style>
