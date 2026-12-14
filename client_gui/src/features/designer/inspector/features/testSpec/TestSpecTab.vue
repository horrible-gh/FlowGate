<template>
  <section class="inspector-test-spec" data-test="inspector-test-spec" :data-status="card?.test.status.value" :data-form="form">
    <InspectorPaneState v-if="card?.test.status.value === 'loading' && !view" state="loading" />
    <InspectorPaneState v-if="card?.test.errorKey.value" state="error" :message="t(k(card.test.errorKey.value))" retryable @retry="card?.reload()" />
    <div class="test-card-lines" data-test="inspector-slot-list">
      <InspectorSlotRow v-if="brief.shown" :name="t(k('slot.brief'))" :id="brief.id" :class="{ 'is-empty': !brief.written }" data-slot="brief" :data-doc="brief.id ?? undefined" :openable="brief.written" @open="openBrief">
        <template #summary>
          <InspectorStatusChip :label="brief.written ? t(k('card.written')) : t(k('empty.blank'))" :tone="brief.written ? 'success' : 'neutral'" data-test="test-card-brief-state" :data-state="brief.written ? 'written' : 'blank'" />
        </template>
        <InspectorOpenButton v-if="brief.written" :title="t(k('open_hint'))" data-test="test-card-brief-open" @click="openBrief" />
        <IconButton :label="t('gui.designer.inspector.slot.edit')" :title="refusals.update.value ?? t('gui.designer.inspector.slot.edit')" variant="secondary" size="sm" :disabled="!brief.editable" data-test="test-card-brief-edit" :data-refused="refusals.update.value !== null ? 'true' : undefined" @click="editBrief">✎</IconButton>
      </InspectorSlotRow>
      <InspectorSlotRow v-for="line in lines" :key="line.key" :name="t(k(`slot.${line.key}`))" :id="line.id" :decision-layout="decisionOf(line).visible" :class="{ 'is-empty': line.blank }" :focus="line.key === 'report' && (stage.stage === 5 || card?.reportRecentlyConfirmed.value)" :data-slot="line.key" :data-doc="line.id" :openable="canOpen(line.kind)" @open="openWindow(line.kind)">
        <template #summary>
          <InspectorStatusChip :label="decisionLabel(line)" :tone="decisionTone(line)"  :data-test="line.key === 'report' ? 'test-spec-state' : `test-card-${line.key}-state`" :data-state="line.key === 'report' ? runState.key : undefined" />
          <!-- F81: a line is its name and its state chip, as on every other card: no text button, no pass tally.
               The pass / fail numbers are in the scenario window only. The report line draws no [업로드] (the server
               makes the report again from the case results); its download stays. -->
        </template>
        <template v-if="line.id" #io><DocumentIoGroup :doc-id="line.id" :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, line.id)" :upload-hidden="line.key === 'report'" /></template>
        <template v-if="line.key === 'scenario'">
          <!-- flowgate.v02.0094: the scenario's AI writing is the line's [AI 호출], as on the other cards' lines: it opens
               the document's AI call window (nothing is written until it runs); the 지시서 window only saves. -->
          <InspectorAiButton v-if="form !== 'legacy' && line.id" :label="t(aiKey)" :title="refusals.update.value ?? aiReason ?? t(aiKey)" :state="writing ? 'running' : 'enabled'" :disabled="refusals.update.value !== null || (!writing && !card?.can('rewriteAll').enabled)" data-test="test-card-scenario-ai" @click="writeScenario" />
          <InspectorHistoryButton v-if="stage.hasScenario && line.id" :count="reviewCount" data-test="test-card-review-history" @click="openDocumentHistory(line.id)" />
        </template>
        <template v-if="line.key === 'report'">
          <IconButton v-if="form !== 'legacy' && runDrawn && !card?.test.availability.value.cancel.visible" :label="t(k('card.run'))" :title="shownReason ? t(k(shownReason)) : t(k('card.run'))" variant="secondary" size="sm" :disabled="!runAvailability.enabled" data-test="test-spec-run" :data-busy="card?.test.busy.value === 'run' ? 'true' : undefined" @click="card?.run()">▶</IconButton>
          <IconButton v-if="form !== 'legacy' && card?.test.availability.value.cancel.visible" :label="t(k('card.cancel'))" :title="shownReason ? t(k(shownReason)) : t(k('card.cancel'))" variant="secondary" size="sm" :disabled="!card.test.availability.value.cancel.enabled" data-test="test-spec-cancel" :data-busy="card.test.busy.value === 'cancel' ? 'true' : undefined" @click="card?.cancel()">■</IconButton>
          <Dropdown v-if="card?.test.history.value.length">
            <template #trigger="{ toggle, triggerAttrs }"><IconButton v-bind="triggerAttrs" :label="t(k('card.run_number'), { n: card.test.history.value[0].number ?? '–' })" :title="t(k('card.run_number'), { n: card.test.history.value[0].number ?? '–' })" variant="secondary" size="sm" data-test="test-card-run-history" @click="toggle">↺</IconButton></template>
            <ul class="test-card-history">
              <!-- F81: #n is the run's fixed number (creation order over every run of the TS, the oldest #1), not its place in
                   this list; it is left out while it cannot be known. -->
              <li v-for="row in card.test.history.value" :key="row.runId" data-test="test-spec-history-row" :data-run="row.runId" :data-number="row.number ?? undefined">
                <template v-if="row.number !== null">#{{ row.number }} · </template>{{ t(k(row.statusKey)) }} · {{ row.at }}
                <span v-if="row.counts">{{ t(k('counts'), { ...row.counts }) }}</span>
                <span v-if="row.verdictKey">{{ t(k(row.verdictKey)) }}</span>
                <!-- F172-30: a run made through a chat says so, with the person who called the chat. -->
                <span v-if="row.chatBy" data-test="test-spec-history-chat">{{ t(k('card.chat_by'), { name: row.chatBy }) }}</span>
              </li>
            </ul>
          </Dropdown>
          <IconButton v-if="stage.canFollow" :label="t(k('card.follow'))" :title="canOpen('follow') ? t(k('card.follow')) : openReason('follow')" variant="secondary" size="sm" :disabled="!canOpen('follow')" data-test="test-card-follow" @click="openWindow('follow')">→</IconButton>
        </template>
        <InspectorHistoryButton v-if="line.key !== 'scenario' && line.id" @click="openDocumentHistory(line.id)" />
        <InspectorOpenButton :disabled="!canOpen(line.kind)" :title="openReason(line.kind)" :data-test="line.key === 'report' ? 'test-spec-open' : 'test-card-scenario-open'" @click="openWindow(line.kind)" />
        <!-- The scenario line draws ✓ only with `scenario_pre_approval`; without it the report line's ✓ confirms both. -->
        <InspectorDocumentDecision v-if="decisionOf(line).visible" :name="t(k(`slot.${line.key}`))"
          :action="decisionOf(line).action" :disabled="decisionOf(line).disabled"
          :reason="decisionOf(line).reason" :approve-text="line.key === 'report' && !preApproval ? t(k('report_decision_hint')) : undefined" @click="decide(line)" />
      </InspectorSlotRow>
    </div>
    <InspectorReason v-if="lines.some(line => line.key === 'report' && line.id) && stage.hasScenario && stage.resultState.key === 'none' && !prepareFailed && !card?.test.runState.value.active && card?.test.status.value === 'ready'" :text="t(k('missing_case_results_lead'))" data-test="test-spec-missing-results">
      <button type="button" class="test-card-record" :disabled="!canOpen('scenario')" :title="openReason('scenario')" data-test="test-spec-record-results" @click="recordResults">{{ t(k('record_results')) }}</button>
    </InspectorReason>
    <InspectorReason v-if="decisions.failure.value" tone="danger" :text="decisions.failure.value" role="alert" data-test="document-decision-failure" />
    <InspectorReason v-if="card?.test.failure.value" tone="danger" :text="t(k(card.test.failure.value.key))" data-test="test-spec-failure" />
    <ToastHost :toasts="toasts" @dismiss="toasts = []" />
    <InspectorReason v-if="runError" tone="danger" :text="t(k(runError.key), { code: runError.code })" data-test="test-spec-run-error" :data-code="runError.code" />
  </section>
</template>
<script setup lang="ts">
import { computed, inject, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Dropdown from '../../../../../components/ui/Dropdown.vue'
import IconButton from '../../../../../components/ui/IconButton.vue'
import ToastHost, { type ToastHostItem } from '../../../../../components/ui/ToastHost.vue'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { useCardDocumentDecisions } from '../../openDocument'
import InspectorDocumentDecision from '../../parts/InspectorDocumentDecision.vue'
import InspectorAiButton from '../../parts/InspectorAiButton.vue'
import InspectorHistoryButton from '../../parts/InspectorHistoryButton.vue'
import InspectorSlotRow from '../../parts/InspectorSlotRow.vue'
import InspectorStatusChip from '../../../../../components/inspector/InspectorStatusChip.vue'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import InspectorPaneState from '../../../../../components/inspector/InspectorPaneState.vue'
import InspectorReason from '../../../../../components/inspector/InspectorReason.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { cardDocumentContext, DocumentIoGroup, openDocumentHistory, useDocumentRefusals } from '../../openDocument'
import { editTestBrief, openTestBrief, testBriefLine } from './testBrief'
import { SCENARIO_RESULT_FOCUS, testBriefSettingOmitted, type TestCardWindowKind } from './testCardSession'
import { testCardPresentation, testSpecLiveRun, testSpecRunError, testSpecWorktreeGaveUp, type TestSpecSlotTone } from './testSpecModel'
import { useTestCard } from './useTestCard'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
// flowgate.v02test.0090: ✎ (the instruction's editor window) is a document change — the server's refusal of
// `project.document.update` turns it off with its sentence.
const refusals = useDocumentRefusals()
const decisions = useCardDocumentDecisions(() => props.target)
const k = (key: string) => `gui.inspector.testSpec.${key}`
const card = useTestCard(() => props.target)
const host = inject(INSPECTOR_HOST, null)
const view = computed(() => card.value?.view.value ?? null)
const stage = computed(() => card.value?.presentation.value ?? testCardPresentation(null))
const form = computed(() => card.value?.test.form.value ?? 'none')
const runState = computed(() => card.value?.test.runState.value ?? stage.value.resultState)
/** flowgate.v02test.0090: why the newest run failed to prepare / execute, as a sentence (the chip keeps "준비 실패"). */
const runError = computed(() => testSpecRunError(runState.value))
/** The newest run failed to prepare: the line says so and asks for no result entry (▶ stays, to run again). */
const prepareFailed = computed(() => runState.value.key === 'prepare_failed')
/** The report line's chip says 준비 실패 (red) whatever the report document's review state is: the newest run made no result. */
const reportPrepareFailed = computed(() => prepareFailed.value && stage.value.stage > 2)
const runAvailability = computed(() => card.value?.can('run') ?? { enabled: false, reason: 'reason.busy' })
/** F81-34: ▶ is not drawn for a project without Git integration (`run_available=false`); a missing working folder is the server's. */
const runDrawn = computed(() => card.value?.test.view.value?.runAvailable !== false)
const liveRun = computed(() => testSpecLiveRun(card.value?.test.view.value ?? null))
// F81-34: a run seen preparing its working folder that the server then gave up shows one passing notice; the line says
// 준비 실패 (the run ended `failed` with no result) and ▶ stays on to start it again.
const toasts = ref<ToastHostItem[]>([])
const preparingSeen = new Set<string>()
watch(liveRun, (run) => { if (run?.phase === 'preparing_worktree') preparingSeen.add(run.runId) }, { immediate: true })
watch(() => card.value?.test.view.value?.lastExecution ?? null, (last) => {
  if (!last || !preparingSeen.has(last.runId) || !testSpecWorktreeGaveUp(last)) return
  preparingSeen.delete(last.runId)
  toasts.value = [{ id: last.runId, message: t(k('run_prepare_failed')), tone: 'warning', duration: 6000 }]
})
const shownReason = computed(() => card.value?.test.availability.value.cancel.visible ? card.value.test.availability.value.cancel.reason : runAvailability.value.reason)
const writing = computed(() => card.value?.writing.value === 'initial' || card.value?.writing.value === 'rewrite-all')
const aiKey = computed(() => `gui.designer.inspector.slot.actions.${writing.value ? 'ai_invoke_running' : 'ai_invoke'}`)
const aiReason = computed(() => { const reason = writing.value ? null : card.value?.can('rewriteAll').reason; return reason ? t(k(reason)) : null })
const reviewCount = computed(() => (card.value?.reviewHistory.data.value?.reviews.length ?? 0) + (card.value?.reviewHistory.data.value?.rejections.length ?? 0))
function canOpen(kind: TestCardWindowKind) {
  return !!card.value && card.value.openReason(kind) === null
}
function openReason(kind: TestCardWindowKind) {
  return t(k(canOpen(kind) ? 'open_hint' : card.value?.openReason(kind) ?? 'reason.busy'))
}
/**
 * [AI 호출] on the scenario line: F81 removed the instruction line (and its ✎), so the scenario's AI writing is this
 * card's document change entry point; the server's refusal of `project.document.update` turns it off too.
 */
function writeScenario() {
  if (refusals.update.value !== null) return
  card.value?.rewriteAll()
}
function openWindow(kind: TestCardWindowKind) {
  if (!canOpen(kind)) return
  card.value?.openWindow(kind)
}
/** [결과 기록 ↗]: the scenario window, its focus on the first case without a result. */
function recordResults() {
  if (canOpen('scenario')) card.value?.openWindow('scenario', SCENARIO_RESULT_FOCUS)
}
// F81-30: the short 지시서 (slot `brief`) above the scenario: no line when omitted in settings; used, 비어 있음 until it
// has text. ✎ writes it (no approval, no review).
// F81-27: ✎ is a document change — the server's refusal of `project.document.update` turns it off, its sentence is
// the button's tooltip, and a press opens no window (editTestBrief returns early while `editable` is false).
const brief = computed(() => {
  const line = testBriefLine(props.target, testBriefSettingOmitted(card.value))
  return { ...line, editable: line.editable && refusals.update.value === null }
})
function openBrief() { openTestBrief(props.target, brief.value) }
function editBrief() { editTestBrief(props.target, brief.value, t(k('slot.brief')), host) }
// F81: the scenario and the report lines, under the 지시서.
interface Line { key: 'scenario' | 'report'; kind: TestCardWindowKind; id: string | null; blank: boolean; label: string; tone: TestSpecSlotTone }
/**
 * The card's document decision slot of a line — where the server keeps the line's document, not a screen name. The
 * scenario (TS) is decided as `scenario` once the decision read names that slot; until then (a server that still keeps
 * the TS in the instruction slot) the TS is decided through `instruction`. The screen shows no instruction line.
 */
const decisionSlot = (line: Line) => (line.key === 'report' ? 'report' : decisions.resource.data.value?.documents?.scenario ? 'scenario' : 'instruction')
/** The cases the scenario window lists (F81-9: 0 cases → the scenario cannot be approved). */
const caseCount = computed(() => (stage.value.hasScenario ? card.value?.cases?.value?.length ?? 0 : 0))
/** `scenario_pre_approval` of the card settings; absent counts as false. */
const preApproval = computed(() => card.value?.settings?.node?.value?.fields?.scenario_pre_approval?.value === true)
/** The shared line decision. The scenario line has none unless `preApproval`; then a scenario without cases cannot be approved (✓ off, "no cases" tooltip). */
function decisionOf(line: Line) {
  const row = decisions.row(decisionSlot(line), line.id)
  if (line.key !== 'scenario') return row
  if (!preApproval.value) return { ...row, visible: false }
  return row.action === 'approve' && caseCount.value === 0 ? { ...row, reason: 'no_cases', disabled: true } : row
}
function decide(line: Line) { const row = decisionOf(line); if (row.visible && !row.disabled) void decisions.decide(decisionSlot(line), line.id) }
function decisionLabel(line: Line) {
  if (line.key === 'report' && reportPrepareFailed.value) return line.label
  const row = decisions.row(decisionSlot(line), line.id)
  return row.authoritative && row.state ? t(`gui.designer.inspector.review_status.${row.state === 'wf_done' ? 'approved' : row.state}`) : line.label
}
function decisionTone(line: Line): TestSpecSlotTone {
  if (line.key === 'report' && reportPrepareFailed.value) return line.tone
  const row = decisions.row(decisionSlot(line), line.id)
  if (!row.authoritative) return line.tone
  return row.state === 'approved' || row.state === 'wf_done' ? 'success'
    : row.state === 'rejected' ? 'danger' : row.state === 'pending_review' ? 'warning' : line.tone
}
const lines = computed<Line[]>(() => {
  const v = view.value, state = stage.value, writing = card.value?.writing.value
  const own = (slot: string) => props.target.cardDocuments.find((line) => line.slot === slot)
  // The TS document also holds what was the instruction; its text stays in the document and is not shown.
  const tsId = v?.tsDocId ?? own('scenario')?.docId ?? own('instruction')?.docId ?? (props.target.docType === 'TS' ? props.target.docId : null)
  const reportId = v?.tsrDocId ?? own('report')?.docId ?? null
  return [
    { key: 'scenario', kind: 'scenario', id: tsId, blank: !state.hasScenario, label: t(k(writing ? 'card.writing' : state.hasScenario ? 'card.written' : 'stage.waiting')), tone: writing ? 'running' : state.hasScenario ? 'success' : 'neutral' },
    { key: 'report', kind: 'report', id: reportId, blank: !state.hasScenario, label: t(k(state.stage <= 2 ? 'empty.after_run' : prepareFailed.value ? 'state.prepare_failed' : state.stage === 6 ? 'card.confirmed' : state.stateKey), { count: state.pending, done: runState.value.done, total: runState.value.total }), tone: state.stage === 4 ? 'running' : reportPrepareFailed.value ? 'danger' : state.tone },
  ]
})
</script>
<style scoped>
.inspector-test-spec, .test-card-lines { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.test-card-summary { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--fg2-muted); font-size: 11.5px; min-width: 0; }
.test-card-danger { color: var(--fg2-status-danger-fg); }
.test-card-record { margin-left: 6px; padding: 0 6px; border: 1px solid var(--fg2-line-strong); border-radius: 6px; background: none; color: var(--fg2-status-info-fg, #5b9cf5); font: inherit; cursor: pointer; }
.test-card-record:disabled { opacity: .5; cursor: default; }
.test-card-history { padding: 8px; margin: 0; max-width: 560px; max-height: 320px; overflow: auto; list-style: none; color: var(--fg2-text); font-size: 12px; }
.test-card-history li { display: flex; flex-wrap: wrap; gap: 6px; padding: 4px; }
@container (max-width: 420px) { .test-card-summary { display: none; } }
</style>
