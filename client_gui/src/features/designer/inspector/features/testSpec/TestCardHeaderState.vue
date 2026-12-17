<template>
  <!-- a card stopped for a person (Intervention required) or on a system error tells that first; the test stage ("Done" once
       every case has a result) says nothing of a rejected report or a refused approval. -->
  <InspectorStatusChip v-if="blocked" :label="t(blocked.labelKey)" :tone="blocked.tone" :title="blockedTitle" dot
    data-test="test-card-header-intervention" :data-card-state="blocked.key" />
  <!-- a result stage its server code run stopped (test_code_run_refused / test_code_run_failed) names that stop and its
       code, never "Ready to run": nothing runs until a command moves the card again. -->
  <InspectorStatusChip v-else-if="codeRunStop" :label="codeRunStop.label" tone="danger" :title="codeRunStop.title" dot
    data-test="test-card-header-code-run-stop" :data-card-state="cardState?.key" />
  <!-- the result verdict ("확인 필요" · "완료") waits while the card still works (its report written or reviewed,
       a rerun on the last results): the card's own state is told until it stops. A live test run keeps its own stage. -->
  <InspectorStatusChip v-else-if="working" :label="t(working.labelKey)" :tone="working.tone" dot
    data-test="test-card-header-working" :data-card-state="working.key" />
  <template v-else-if="card">
    <InspectorStatusChip :label="label" :tone="card.presentation.value.tone" dot data-test="test-card-header-state" :data-stage="card.presentation.value.stage" />
    <InspectorStatusChip v-if="card.presentation.value.resultState.key === 'unchecked'" :label="t(k('stage.unchecked'))" tone="neutral" />
  </template>
</template>
<script setup lang="ts">
// the test card windows are not drawn here (the header goes with the selection) but by the Frame's
// windows host (TestCardWindowHost), so a selection change or a click elsewhere never closes them.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { cardStateReasonText, inspectorCardState, type InspectorTarget } from '../../inspectorTarget'
import { codeRunReasonText } from '../../../center/graph/cardStateView'
import InspectorStatusChip from '../../../../../components/inspector/InspectorStatusChip.vue'
import { useTestCard } from './useTestCard'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.${key}`
const card = useTestCard(() => props.target)
const cardState = computed(() => inspectorCardState(props.target))
const blocked = computed(() => {
  const state = cardState.value
  return state && (state.key === 'needs_intervention' || state.key === 'system_error') ? state : null
})
const working = computed(() => {
  const state = cardState.value
  const stage = card.value?.presentation.value.stage
  return state?.phase === 'working' && (stage === 5 || stage === 6) ? state : null
})
const blockedTitle = computed(() => (blocked.value ? cardStateReasonText(blocked.value, t) ?? undefined : undefined))
const codeRunStop = computed(() => {
  const state = cardState.value
  const title = state?.key === 'ai_unavailable' ? codeRunReasonText(state.reason, t) : null
  return title ? { label: codeRunReasonText(state!.reason!.split(':')[0], t)!, title } : null
})
const label = computed(() => {
  const state = card.value?.presentation.value
  const run = card.value?.test.runState.value
  return state ? t(k(state.stateKey), { count: state.pending, done: run?.done ?? 0, total: run?.total ?? 0 }) : ''
})
</script>
