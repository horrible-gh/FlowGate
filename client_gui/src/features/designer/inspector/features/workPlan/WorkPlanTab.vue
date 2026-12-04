<template>
  <!-- the WP summary of the documents tab (row). A thin container:
       useWorkPlan reads, workPlanModel summarizes.
       flowgate.v02.0051 stage 2 — the v7 작업계획 card (0035 plan.m.*): the 작업계획 (WP) slot line and the
       전개 result line (empty "전개 전": no deploy API), built from the common slot list part.
       flowgate.v02.0053 T#5 (0053 CH) — 작업계획 · 전개 are the card's documents (made when it was placed): both
       open (document icon or name); no type code in a name.
       (CH) — the 0048 details (rev, totals, provider assignment, one row per
       card, "Step 편집은 …") are gone: the plan itself shows them in its document window. Under the lines
       stays what an operator acts on — how many cards the workflow started, and a warning when Steps
       have no AI assigned. The `rev n · Step n` line summary is gone as well.
       flowgate.v02.0072 T#3 — the documents area is the one 「작업계획」 line (the 전개 document line is gone; the header's
       ⇉ 전개 actions stay as they were). Its document icon / name open the plan in the v0.2 work plan edit window
       (features/workPlanWindow through openDocument.ts: quantities, Steps, ✎ → the Step window), not the document
       window; the line's history, [업로드][다운로드], [작성] (no document yet) and [AI 호출] stay the card line's.
       (R) — one way in: the line has no ✎ (the document icon / name open it).
       no dashed block under the line — a plan with no started cards shows no progress line
       (the block was not a drop target; the the earlier implementation placeholder is gone). -->
  <section class="inspector-work-plan" data-test="inspector-work-plan" :data-status="status" :data-has-document="hasDocument ? 'true' : 'false'">
    <InspectorSlotList :write-refusal="refusals.update.value ?? refusals.create.value" :decisions="documentDecisions" :slots="lines" @open="openLine" @history="historyLine" @action="actionLine">
      <!-- flowgate.v02.0068 T#1: a document line's [업로드][다운로드]. -->
      <template #io="{ docId }"><DocumentIoGroup :doc-id="docId"  :project-id="target.projectId" :group-id="target.flowId" /></template>
    </InspectorSlotList>

    <div v-if="hasDocument" :key="target.docId ?? undefined" class="inspector-work-plan-status" data-test="work-plan-status">
      <InspectorPaneState v-if="status === 'loading' && !view" state="loading" />
      <InspectorPaneState v-else-if="errorKey && !view" state="error" :message="t(k(errorKey))" retryable @retry="reload" />
      <template v-else-if="view">
        <InspectorPaneState v-if="errorKey" state="error" :message="t(k(errorKey))" retryable @retry="reload" />
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { useCardDocumentDecisions, useDocumentRefusals } from '../../openDocument'
import { computed, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import InspectorPaneState from '../../../../../components/inspector/InspectorPaneState.vue'
import InspectorSlotList, { type InspectorSlotView, type SlotActionKey } from '../../parts/InspectorSlotList.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { cardLineRow, DocumentIoGroup, openCardLineAction, openDocumentHistory, openWorkPlan } from '../../openDocument'
import { workPlanSlotFocus, workPlanSlotState } from './workPlanModel'
import { useWorkPlan } from './useWorkPlan'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t, te } = useI18n()
// The server's refusals of changing the card's documents: [작성] goes off with the reason; the plan window opens locked with it.
const refusals = useDocumentRefusals()

const host = inject(INSPECTOR_HOST, null)

const k = (key: string) => `gui.inspector.workPlan.${key}`

const { view, status, errorKey, reload } = useWorkPlan(() => props.target)

const hasDocument = computed(() => props.target.docId !== null)

/**
 * The document icon (or the name): the earlier change the earlier implementation — the plan's work plan edit window (read only there when the
 * Flow is: ownership conflict, revision view, its run lock).
 */
function openLine(line: InspectorSlotView) {
  if (line.id) openWorkPlan(props.target, line.id, host, () => refusals.update.value)
}

/** The history button: the line's review·rejection history window. */
function historyLine(line: InspectorSlotView) {
  if (line.id) openDocumentHistory(line.id)
}

/**
 * flowgate.v02.0056 F2-2: a row action of a card line — [작성] opens the line's write window (a plan line is made as an
 * empty plan), [AI 호출] the document's AI call window (openCardLineAction; the Canvas is read again after them).
 */
function actionLine(line: InspectorSlotView, key: SlotActionKey) {
  openCardLineAction(props.target, line, key, host)
}

function stateOf(reviewStatus: string | null, docStatus: string | null) {
  const state = workPlanSlotState(reviewStatus, docStatus)
  const stateKey = state ? `gui.designer.inspector.${state.key}` : ''
  return { state, view: state ? { label: te(stateKey) ? t(stateKey) : state.raw, tone: state.tone } : null }
}

/**
 * The plan line: the card's plan document (made when the card was placed, the earlier change the earlier implementation), else the bound
 * plan; a line without a document says why. the earlier change the earlier implementation: the one document line (the requirement, the earlier implementation —
 * the deployment line is not shown).
 */
const lines = computed<InspectorSlotView[]>(() => {
  const target = props.target
  const ownPlan = target.cardDocuments.find((line) => line.slot === 'plan')
  const planId = ownPlan ? ownPlan.docId : target.docId
  const planState = ownPlan ? stateOf(ownPlan.docReviewStatus, ownPlan.status) : stateOf(target.docReviewStatus, target.docStatus)
  const plan: InspectorSlotView =
    planId !== null
      ? {
          key: 'plan',
          name: t(k('slot.plan')),
          // the kind's key travels with the line (see openCardLineAction).
          nameKey: k('slot.plan'),
          id: planId,
          state: planState.view,
          focus: workPlanSlotFocus(planState.state),
          danger: planState.state?.tone === 'danger',
          open: 'enabled',
        }
      : { key: 'plan', name: t(k('slot.plan')), nameKey: k('slot.plan'), empty: true }
  // flowgate.v02.0056 F2-2: 문서 없음 [작성] · the history number · [AI 호출] of the card's own line (a WP / M line is
  // never "비어 있음" — O3 §4-1 has_body is always true there).
  return [{ ...plan, ...cardLineRow(target, plan, 'plan') }]
})

const documentDecisions = useCardDocumentDecisions(() => props.target)
</script>

<style scoped>
.inspector-work-plan {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--fg2-line);
  font-size: 12px;
}

/* One short line under the slots: the progress, then the warning when Steps have no AI. */
.inspector-work-plan-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 14px;
  min-width: 0;
  padding: 0 2px;
}

.inspector-work-plan-progress {
  color: var(--fg2-muted);
  font-size: 11.5px;
}

.inspector-work-plan-warning {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #ffc75d;
  font-size: 11.5px;
  font-weight: 600;
}
</style>
