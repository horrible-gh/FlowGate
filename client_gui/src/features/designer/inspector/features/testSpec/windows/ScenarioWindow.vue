<template>
  <ModelessShell kind-color="#f0a23a" v-if="card && state" ref="shell" :open="state.open" :minimized="state.minimized" :title="t(k('title'))"
    :initial-x="geometry('x', 90)" :initial-y="geometry('y', 80)" :initial-width="geometry('width', 1040)" :initial-height="geometry('height', 640)"
    :close-on-escape="false" :close-disabled="testCaseWindowBusy" @update:minimized="state.minimized = $event" @close="close">
    <template #header>{{ t(k('title')) }}</template>
    <template #actions>
      <span class="window-actions" @mousedown.stop>
      <Button v-if="testCaseWindowOpener" size="sm" :disabled="testCaseWindowBusy" data-test="scenario-test-cases" @click="openTestCases"><svg class="test-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3.5h16v17H4z M7.2 9l1.4 1.4L11 7.8 M13.5 9h3.5 M7.2 15.5l1.4 1.4L11 14.3 M13.5 15.5h3.5" /></svg>{{ t('gui.designer.shell.tool_test') }}</Button>
      <Button size="sm" :disabled="!addable" :loading="cases.busy.value === 'ensure'" data-test="scenario-add" @click="openCase(NEW_SCENARIO_CASE)">{{ t(k('add')) }}</Button>
      </span>
    </template>
    <!-- the list reads and writes the scenario API only (testScenario.ts); a case opens in its own case window beside this one. -->
    <div ref="scenarioRoot" class="scenario" data-test="scenario-window" :data-status="cases.status.value">
      <h3>{{ t(k('cases')) }}</h3>
      <InspectorPaneState v-if="cases.status.value === 'error'" state="error" retryable @retry="cases.load()" />
      <InspectorPaneState v-else-if="cases.status.value === 'loading'" state="loading" />
      <!-- the list is case id · title · 실시 · 결과 · 첨부 · ✎; its summary line is the 결과 tally. No scenario yet: an empty list. -->
      <TestScenarioList v-else :rows="rows" :pending-case-ids="pending" :timeout-labels="timeoutLabels" reviews="ready" interactive
        @open="openCase(caseIdOf($event))" @evidence="openCase(caseIdOf($event), true)" />
      <InspectorReason v-if="failureText" tone="danger" :text="failureText" data-test="scenario-failure" />
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import { TestScenarioList } from '@/features/documentWindow'
import InspectorReason from '@/components/inspector/InspectorReason.vue'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { NEW_SCENARIO_CASE, scenarioCaseTimeout, scenarioExecution, scenarioListRow, useScenarioCases, useScenarioWindow } from './scenarioWindowModel'
import { durationParts } from '../../../parts/durationModel'
import { SCENARIO_RESULT_FOCUS, testCaseWindowBusy, testCaseWindowOpener } from '../testCardSession'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.scenario.${key}`
const { card, shell, state, close, geometry } = useScenarioWindow(() => props.target, 'scenario')
const cases = useScenarioCases(() => props.target)
watch(() => state.value?.open, (open) => { if (open) void cases.load() }, { immediate: true })
const scenarioRoot = ref<HTMLElement | null>(null)
// [결과 기록 ↗]: the first case without a result (else the first case) takes the focus once the list is drawn.
watch(() => !!state.value?.open && state.value.caseId === SCENARIO_RESULT_FOCUS && cases.status.value !== 'loading', async (due) => {
  if (!due) return
  await nextTick()
  const root = scenarioRoot.value
  const button = root?.querySelector<HTMLElement>('tr[data-result="not_run"] [data-test="test-scenario-open"]')
    ?? root?.querySelector<HTMLElement>('[data-test="test-scenario-open"]')
  button?.scrollIntoView({ block: 'nearest' })
  button?.focus()
  if (state.value) state.value.caseId = null
}, { immediate: true })
const items = computed(() => cases.view.value?.cases ?? [])
/** The list's rows: a case shows its number as its id; 실시 · 결과 · 📎 come from the scenario's current state. */
const rows = computed(() => items.value.map(item => scenarioListRow(item, cases.runs.value[item.caseId] ?? [], cases.remarks.value[item.caseId] ?? [])))
/** Cases a run is running now: shown as running (실행 중), not as their previous 실시. */
const pending = computed(() => items.value.filter(item => scenarioExecution(item) === 'running').map(item => item.caseLabel))
/**
 * each code case's time limit as words ("⏱ 2 min" beside its title): its own, else the card's ⚙ time per verification
 * (`verify_run_sec`) it runs with — the same rule (scenarioCaseTimeout) as the case window's time limit.
 */
const cardTimeout = computed(() => card.value?.settings.durationShown('verify_run_sec') ?? null)
const timeoutLabels = computed<Record<string, string>>(() => Object.fromEntries(items.value
  .filter(item => item.checkMethod === 'code')
  .map(item => [item.caseLabel, durationParts(scenarioCaseTimeout(item.timeoutSec, cardTimeout.value)).map(([n, part]) => t(`gui.designer.inspector.run_settings.duration.part_${part}`, { n })).join(' ')])))
const caseIdOf = (label: string) => items.value.find(item => item.caseLabel === label)?.caseId ?? label
/** [＋ 케이스 추가] also on a card without a scenario: the first case makes it (the case window's [저장]). */
const addable = computed(() => !cases.readOnly.value && !cases.busy.value && (cases.status.value === 'ready' || cases.status.value === 'none'))
/** [테스트]: the Flow's test case window, to put its cases in this card. */
function openTestCases() {
  const { projectId, flowId, nodeId, cardRef } = props.target
  testCaseWindowOpener.value?.({ projectId, flowId, nodeKey: nodeId, label: cardRef?.local ?? '', open: () => !!state.value?.open,
    addable: () => addable.value, ended: () => props.target.nodeRun?.status === 'done' })
}
function openCase(caseId: string, evidence = false) { card.value?.openWindow('case', caseId, { evidence }) }
// a refusal (a failed create of the first case's scenario too) is one line under the list with its code.
const failureText = computed(() => {
  const failure = cases.failure.value
  return failure ? [t(`gui.inspector.testSpec.${failure.key}`), failure.code].filter(Boolean).join(' · ') : ''
})
</script>
<style scoped>
.scenario { color: var(--fg2-text); font-size: var(--fg2-control-font-size); position: relative; display: flex; flex-direction: column; gap: 10px; }
.window-actions { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; max-width: 65vw; }
.test-icon { flex: none; width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
h3 { display: flex; gap: 14px; align-items: center; margin: 0; font-size: 13px; }
</style>
