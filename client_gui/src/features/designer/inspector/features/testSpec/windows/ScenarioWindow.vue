<template>
  <ModelessShell kind-color="#f0a23a" v-if="card && state" ref="shell" :open="state.open" :minimized="state.minimized" :title="t(w('title'))"
    :initial-x="geometry('x', 90)" :initial-y="geometry('y', 80)" :initial-width="geometry('width', 1040)" :initial-height="geometry('height', 640)"
    :close-on-escape="false" @update:minimized="state.minimized = $event" @close="close">
    <template #header>{{ t(w('title')) }}</template>
    <!-- the case window (F198-4 design 6): every read and write goes through the scenario API (useScenarioCases). -->
    <div class="scenario" data-test="scenario-window" :data-status="cases.status.value">
      <InspectorPaneState v-if="cases.status.value === 'loading'" state="loading" />
      <InspectorPaneState v-else-if="cases.status.value === 'error'" state="error" retryable @retry="cases.load()" />
      <div v-else-if="cases.status.value === 'none'" class="cw-actions">
        <Button size="sm" :disabled="cases.readOnly.value || !!cases.busy.value" :loading="cases.busy.value === 'ensure'" data-test="cw-create" @click="cases.ensure()">{{ t(k('create')) }}</Button>
        <InspectorReason v-if="failureText" tone="danger" :text="failureText" data-test="cw-failure" />
      </div>
      <template v-else-if="view">
        <header class="cw-head">
          <span data-test="cw-title">{{ t(k('scenario'), { title: view.scenario.title }) }}</span>
          <span v-if="view.approval" class="cw-approval" data-test="cw-approval">{{ approvalText }}</span>
          <button v-if="changedLabels.length" type="button" class="cw-link" data-test="cw-changed" @click="changedOpen = !changedOpen">{{ t(k('changed_since'), { n: changedLabels.length }) }}</button>
        </header>
        <ul v-if="changedOpen && changedLabels.length" class="cw-changed" data-test="cw-changed-list"><li v-for="label in changedLabels" :key="label">{{ label }}</li></ul>
        <div class="cw-actions">
          <Button size="sm" :disabled="!writable" data-test="cw-add" @click="cases.openCase(NEW_SCENARIO_CASE)">{{ t(k('add')) }}</Button>
          <Button size="sm" variant="secondary" :disabled="!writable || !cases.selected.value.length" :loading="cases.busy.value === 'run' && running === 'selected'" data-test="cw-run-selected" @click="run('selected')">{{ t(k('run_selected')) }}</Button>
          <Button size="sm" variant="secondary" :disabled="!writable" :loading="cases.busy.value === 'run' && running === 'open'" data-test="cw-run-open" @click="run('open')">{{ t(k('run_open')) }}</Button>
        </div>
        <InspectorReason v-if="failureText" tone="danger" :text="failureText" data-test="cw-failure" />
        <div class="table-scroll"><table data-test="cw-table">
          <thead><tr><th /><th>{{ t(k('col_label')) }}</th><th>{{ t(k('col_title')) }}</th><th>{{ t(k('col_required')) }}</th><th>{{ t(k('col_run')) }}</th>
            <th>{{ t(k('col_outcome')) }}</th><th>{{ t(k('col_review')) }}</th><th>{{ t(k('col_last')) }}</th><th>{{ t(k('col_evidence')) }}</th><th>{{ t(k('col_remarks')) }}</th></tr></thead>
          <tbody>
            <tr v-for="row in rows" :key="row.item.caseId" data-test="cw-row" :data-case="row.item.caseLabel" :data-run="row.item.current?.runState" :class="{ 'cw-row--open': cases.detail.value?.caseId === row.item.caseId }">
              <td><input v-model="cases.selected.value" type="checkbox" :value="row.item.caseId" :aria-label="row.item.caseLabel" data-test="cw-select" /></td>
              <td class="cw-id">{{ row.item.caseLabel }}</td>
              <td><button type="button" class="cw-open" data-test="cw-open" @click="cases.openCase(row.item.caseId)">{{ row.item.title || row.item.caseLabel }}</button></td>
              <td>{{ row.item.required ? '●' : '' }}</td>
              <td data-test="cw-run">{{ row.run }}</td>
              <td :class="{ 'cw-prev': row.outcomePrevious }" data-test="cw-outcome">{{ row.outcome }}</td>
              <td :class="{ 'cw-prev': row.reviewPrevious }" data-test="cw-review">{{ row.review }}</td>
              <td data-test="cw-last">{{ row.last }}</td>
              <td data-test="cw-evidence">{{ row.extras?.evidence ?? '' }}</td>
              <td data-test="cw-remarks">{{ row.extras?.remarks ?? '' }}</td>
            </tr>
          </tbody>
        </table></div>
        <button v-if="view.removedCaseCount" type="button" class="cw-link" data-test="cw-removed" @click="toggleRemoved">{{ t(k('removed'), { n: view.removedCaseCount }) }}</button>
        <ul v-if="removedOpen && cases.removed.value" class="cw-removed" data-test="cw-removed-list">
          <li v-for="item in cases.removed.value" :key="item.caseId"><button type="button" class="cw-open" data-test="cw-removed-open" @click="cases.openCase(item.caseId)">{{ item.caseLabel }} · {{ item.title }}</button>
            <span class="cw-muted">{{ when(item.removedAt) }}</span></li>
        </ul>
      </template>
      <!-- the case detail: definition (edit), definition history, runs, reviews, evidence (by run + unbound) and remarks. -->
      <section v-if="cases.detail.value && draft" class="cw-detail" data-test="cw-detail">
        <header class="cw-detail-head"><b data-test="cw-detail-title">{{ detailTitle }}</b>
          <Button size="sm" variant="secondary" data-test="cw-detail-close" @click="cases.closeCase()">{{ t(c('close')) }}</Button></header>
        <InspectorReason v-if="failureText" tone="danger" :text="failureText" />
        <h4>{{ t(k('definition')) }}</h4>
        <div class="cw-form" :class="{ 'cw-form--locked': locked }">
          <label v-if="adding"><span>{{ t(k('col_label')) }}</span><Input v-model="draft.label" data-test="cw-field-label" /></label>
          <label><span>{{ t(c('title')) }}</span><Input v-model="draft.title" :disabled="locked" data-test="cw-field-title" /></label>
          <label><span>{{ t(c('content')) }}</span><Textarea v-model="draft.content" :rows="2" :disabled="locked" data-test="cw-field-content" /></label>
          <label><span>{{ t(c('procedure')) }}</span><Textarea v-model="draft.procedure" :rows="3" :disabled="locked" data-test="cw-field-procedure" /></label>
          <label><span>{{ t(c('expected')) }}</span><Textarea v-model="draft.expected" :rows="2" :disabled="locked" data-test="cw-field-expected" /></label>
          <div class="cw-field"><span>{{ t(c('mode')) }}</span><InspectorSegment :model-value="mode" :options="modeOptions" :disabled="locked" :aria-label="t(c('mode'))" data-test="cw-field-mode" @update:model-value="pickMode" /></div>
          <template v-if="draft.checkMethod === 'code'">
            <label><span>{{ t(c('command')) }}</span><Input v-model="draft.runCommand" class="mono" :disabled="locked" data-test="cw-field-command" /></label>
            <label><span>{{ t(c('timeout')) }}</span><Input :model-value="draft.timeoutSec === null ? '' : String(draft.timeoutSec)" :disabled="locked" data-test="cw-field-timeout" @update:model-value="setTimeoutSec" /></label>
          </template>
          <label><span>{{ t(k('run_cwd')) }}</span><Input v-model="draft.runCwd" class="mono" :disabled="locked" data-test="cw-field-cwd" /></label>
          <label><span>{{ t(k('automation_ref')) }}</span><Input v-model="draft.automationRef" class="mono" :disabled="locked" data-test="cw-field-target" /></label>
          <label class="cw-check"><span>{{ t(k('col_required')) }}</span><input v-model="draft.required" type="checkbox" :disabled="locked" data-test="cw-field-required" /></label>
        </div>
        <div class="cw-actions cw-actions--end">
          <Button v-if="!adding && detailItem?.state === 'active'" size="sm" variant="secondary" :disabled="!writable" :loading="cases.busy.value === 'remove'" data-test="cw-remove" @click="removeCase">{{ t(c('delete')) }}</Button>
          <Button size="sm" :disabled="locked || !savable" :loading="cases.busy.value === 'save'" data-test="cw-save" @click="save">{{ t(c('save')) }}</Button>
        </div>
        <template v-if="detailItem && detailItem.state === 'active'">
          <div class="cw-actions" data-test="cw-run-actions">
            <Button v-if="!liveRun" size="sm" :disabled="!writable" :loading="cases.busy.value === 'run'" data-test="cw-start" @click="cases.runCase(detailItem.caseId)">{{ t(k('start')) }}</Button>
            <template v-else>
              <Button size="sm" variant="secondary" :disabled="!writable" :loading="cases.busy.value === 'cancel'" data-test="cw-cancel" @click="cases.cancelRun(liveRun)">{{ t(k('cancel')) }}</Button>
              <Button v-if="detailItem.checkMethod !== 'code'" size="sm" :disabled="!writable" data-test="cw-record-open" @click="recording = !recording">{{ t(k('record')) }}</Button>
            </template>
          </div>
          <div v-if="recording && liveRun && detailItem.checkMethod !== 'code'" class="cw-record" data-test="cw-record">
            <InspectorSegment v-model="entry" :options="entryOptions" :aria-label="t(k('record'))" data-test="cw-record-state" />
            <Input v-if="entry === 'broken' || entry === 'skipped'" v-model="entryReason" data-test="cw-record-reason" />
            <Button size="sm" :disabled="!writable || !entryReady" :loading="cases.busy.value === 'result'" data-test="cw-record-submit" @click="record">{{ t(k('record')) }}</Button>
          </div>
        </template>
        <template v-if="history">
          <h4>{{ t(k('versions')) }}</h4>
          <ul class="cw-list" data-test="cw-versions"><li v-for="version in [...history.versions].reverse()" :key="version.definitionVersion">v{{ version.definitionVersion }} · {{ version.changedBy }} · {{ when(version.changedAt) }}
            <span v-if="version.changeNote"> · {{ version.changeNote }}</span><span v-if="version.sourceRevision"> · r{{ version.sourceRevision.first }}–{{ version.sourceRevision.last }}</span>
            <span v-if="!version.restored" class="cw-warn" data-test="cw-unrestored"> · {{ t(k('unrestored')) }}</span></li></ul>
          <h4>{{ t(k('runs')) }}</h4>
          <ul class="cw-list" data-test="cw-runs"><li v-for="item in [...history.runs].reverse()" :key="item.execId" data-test="cw-run-row">{{ when(item.startedAt) }} · {{ by(item.actorKind, item.actorName) }}
            <span v-if="item.sourceCommit"> · {{ item.sourceCommit.slice(0, 7) }}{{ item.sourceDirty ? '*' : '' }}</span> · {{ runWord(item.state) }}<span v-if="item.outcome"> · {{ item.outcome }}</span>
            <span v-if="item.brokenReason || item.skipReason" class="cw-muted"> · {{ item.brokenReason || item.skipReason }}</span><span v-if="item.evidence.length"> · 📎 {{ item.evidence.length }}</span></li></ul>
          <h4>{{ t(k('reviews')) }}</h4>
          <ul class="cw-list" data-test="cw-reviews"><li v-for="item in [...history.reviews].reverse()" :key="item.reviewId">{{ t(k(`review_${item.execId || item.verdict === 'pass' ? item.verdict : 'fail_no_run'}`)) }} · {{ by(item.reviewerKind, item.reviewerName) }} · {{ when(item.createdAt) }}
            <span v-if="item.note" class="cw-muted"> · {{ item.note }}</span></li></ul>
          <h4>{{ t(k('evidence')) }}</h4>
          <ul class="cw-list" data-test="cw-evidence-list">
            <template v-for="item in [...history.runs].reverse()" :key="item.execId"><li v-for="file in item.evidence" :key="file.evidenceId">{{ when(item.startedAt) }} ·
              <button type="button" class="cw-link" data-test="cw-evidence-file" @click="cases.download(file.evidenceId)">{{ file.kind }}</button> · {{ file.createdByKind }}</li></template>
          </ul>
          <template v-if="history.unboundEvidence.length">
            <h5>{{ t(k('unbound')) }}</h5>
            <ul class="cw-list" data-test="cw-unbound"><li v-for="file in history.unboundEvidence" :key="file.evidenceId"><button type="button" class="cw-link" @click="cases.download(file.evidenceId)">{{ file.kind }}</button> · {{ when(file.createdAt) }}</li></ul>
          </template>
          <h4>{{ t(k('remarks')) }}</h4>
          <ul class="cw-list" data-test="cw-remark-list"><li v-for="item in history.remarks" :key="item.remarkId">{{ item.authorName || by(item.authorKind, null) }} · {{ when(item.createdAt) }} · {{ item.text }}</li></ul>
          <p v-if="!history.remarks.length" class="cw-muted">{{ t('gui.inspector.testSpec.window.remark.empty') }}</p>
          <div v-if="detailItem?.state === 'active'" class="cw-remark-new"><Textarea v-model="remark" :rows="2" :disabled="!writable" :placeholder="t('gui.inspector.testSpec.window.remark.placeholder')" data-test="cw-remark-text" @keydown.ctrl.enter.prevent="addRemark" />
            <Button size="sm" :disabled="!writable || !remark.trim()" :loading="cases.busy.value === 'remark'" data-test="cw-remark-submit" @click="addRemark">{{ t('gui.inspector.testSpec.window.remark.submit') }}</Button></div>
        </template>
      </section>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import Textarea from '@/components/ui/Textarea.vue'
import InspectorReason from '@/components/inspector/InspectorReason.vue'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import { documentHistoryWhen } from '@/features/documentWindow'
import type { TestScenarioCase, TestScenarioRunState } from '@/features/document'
import InspectorSegment from '../../../parts/InspectorSegment.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { SCENARIO_RESULT_FOCUS } from '../testCardSession'
import { NEW_SCENARIO_CASE, nextScenarioCaseLabel, scenarioCaseChanges, scenarioCaseFields, scenarioChangedLabels, sessionDraft, useScenarioCases, useScenarioWindow, type ScenarioCaseDraft } from './scenarioWindowModel'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.cases.${key}`
const w = (key: string) => `gui.inspector.testSpec.window.scenario.${key}`
const c = (key: string) => `gui.inspector.testSpec.window.case.${key}`
const { card, shell, state, close, geometry } = useScenarioWindow(() => props.target, 'scenario')
const cases = useScenarioCases(() => props.target)
const view = computed(() => cases.view.value)
watch(() => state.value?.open, (open) => { if (open) void cases.load() }, { immediate: true })
// the header's [결과 기록 ↗] request of the document era: the list is the case window now, nothing to focus.
watch(() => state.value?.caseId, (id) => { if (id === SCENARIO_RESULT_FOCUS && state.value) state.value.caseId = null }, { immediate: true })
const writable = computed(() => !cases.readOnly.value && !cases.busy.value)
const when = (at: string | null | undefined) => (at ? documentHistoryWhen(at) : '')
const by = (kind: string, name: string | null) => name || (kind === 'ai' || kind === 'human' ? t(c(`by_${kind}`)) : kind)
const runWord = (runState: TestScenarioRunState) => t(k(`run_${runState}`))

// ── the list ───────────────────────────────────────────────────────────────────────────────────────────────────
const approvalText = computed(() => {
  const approval = view.value?.approval
  if (!approval) return ''
  const words = t(k('approved'), { at: when(approval.approvedAt) })
  return approval.approvalKind === 'review_pass' ? `${words} (${t(k('kind_review_pass'))})` : words
})
const changedOpen = ref(false), removedOpen = ref(false)
const changedLabels = computed(() => scenarioChangedLabels(view.value, cases.removed.value ?? []))
function runLabel(item: TestScenarioCase): string {
  const current = item.current
  if (!current) return ''
  return current.runState === 'rerun_needed' ? t(k('run_rerun_needed'), { reason: t(k(`reason_${current.rerunReason ?? 'definition_changed'}`)) }) : runWord(current.runState)
}
/** A row's words: a case to run again shows its previous result and review muted as 「이전:」, never blanked. */
const rows = computed(() => (view.value?.cases ?? []).map((item) => {
  const current = item.current, rerun = current?.runState === 'rerun_needed'
  const previousOutcome = rerun ? current?.previousRun?.outcome ?? null : null
  const review = current?.review, previousReview = rerun ? current?.previousReview ?? null : null
  const reviewWords = previousReview ? t(k('previous'), { value: t(k(`review_${previousReview.verdict}`)) })
    : current ? [t(k(`review_${current.reviewResult}`)), review ? by(review.reviewerKind, null) : null, review ? when(review.createdAt) : null].filter(Boolean).join(' · ') : ''
  const extras = cases.extras.value[item.caseId]
  return { item, run: runLabel(item), outcome: previousOutcome ? t(k('previous'), { value: previousOutcome }) : current?.outcome ?? '-',
    outcomePrevious: !!previousOutcome, review: reviewWords, reviewPrevious: !!previousReview, last: when(extras?.lastRunAt) || '-', extras }
}))
const running = ref<'selected' | 'open' | null>(null)
async function run(which: 'selected' | 'open') {
  running.value = which
  try { await (which === 'selected' ? cases.runSelected() : cases.runOpen()) } finally { running.value = null }
}
async function toggleRemoved() { removedOpen.value = !removedOpen.value; if (removedOpen.value) await cases.showRemoved() }
const failureText = computed(() => {
  const failure = cases.failure.value
  return failure ? [t(`gui.inspector.testSpec.${failure.key}`), failure.code].filter(Boolean).join(' · ') : ''
})

// ── the case detail ────────────────────────────────────────────────────────────────────────────────────────────
const adding = computed(() => cases.detail.value?.caseId === NEW_SCENARIO_CASE)
const detailItem = computed(() => cases.detail.value?.item ?? null)
const history = computed(() => cases.detail.value?.history ?? null)
const drafts = reactive<Record<string, unknown>>({})
/** The case's draft: kept per case and definition version, so a change read from the server starts a fresh one. */
const draft = computed<ScenarioCaseDraft | null>(() => {
  const open = cases.detail.value
  if (!open) return null
  if (open.caseId === NEW_SCENARIO_CASE) {
    const labels = [...(view.value?.cases ?? []), ...(cases.removed.value ?? [])].map(item => item.caseLabel)
    return sessionDraft<ScenarioCaseDraft>(drafts, NEW_SCENARIO_CASE, () => ({ label: nextScenarioCaseLabel(labels), ...scenarioCaseFields(null) }))
  }
  const item = open.item
  return item ? sessionDraft<ScenarioCaseDraft>(drafts, `${item.caseId}:${item.definitionVersion}:${item.title}:${item.required}`, () => ({ label: item.caseLabel, ...scenarioCaseFields(item) })) : null
})
const detailTitle = computed(() => adding.value ? t(k('add')) : [detailItem.value?.caseLabel, detailItem.value?.title].filter(Boolean).join(' · '))
const locked = computed(() => !writable.value || (!adding.value && detailItem.value?.state !== 'active'))
const savable = computed(() => {
  const d = draft.value
  if (!d || !d.title.trim() || !d.procedure.trim() || !d.expected.trim()) return false
  return adding.value ? !!d.label.trim() : !!detailItem.value && Object.keys(scenarioCaseChanges(detailItem.value, d)).length > 0
})
async function save() {
  const d = draft.value
  if (!d || !savable.value) return
  const made = adding.value
  if (await cases.saveCase(d) && made) delete drafts[NEW_SCENARIO_CASE]
}
async function removeCase() { const item = detailItem.value; if (item) await cases.removeCase(item.caseId) }
type Mode = 'code' | 'ai' | 'human' | 'external'
const mode = computed<Mode>(() => draft.value?.checkMethod === 'code' ? 'code' : draft.value?.checker ?? 'human')
const modeOptions = computed(() => (['code', 'ai', 'human', ...(mode.value === 'external' ? ['external'] : [])] as Mode[]).map(value => ({ value, label: t(c(value)) })))
function pickMode(value: string) {
  const d = draft.value
  if (!d || locked.value) return
  if (value === 'code') { d.checkMethod = 'code'; return }
  d.checkMethod = 'manual'; d.checker = value as 'ai' | 'human' | 'external'
}
function setTimeoutSec(value: string) { if (draft.value) draft.value.timeoutSec = /^\d+$/.test(value.trim()) ? Number(value.trim()) : null }
/** The case's run in flight: the one [취소] and, for a manual case, [결과 기록] act on. */
const liveRun = computed(() => detailItem.value?.current?.runState === 'running' ? detailItem.value.current.execId : null)
const recording = ref(false), entry = ref('pass'), entryReason = ref('')
const entryOptions = computed(() => [{ value: 'pass', label: 'pass' }, { value: 'fail', label: 'fail' }, { value: 'broken', label: runWord('broken') }, { value: 'skipped', label: runWord('skipped') }])
const entryReady = computed(() => entry.value === 'pass' || entry.value === 'fail' || !!entryReason.value.trim())
watch(() => cases.detail.value?.caseId, () => { recording.value = false; entry.value = 'pass'; entryReason.value = ''; remark.value = '' })
async function record() {
  const execId = liveRun.value
  if (!execId || !entryReady.value) return
  const value = entry.value
  const ok = await cases.recordResult(execId, value === 'pass' || value === 'fail' ? { state: 'done', outcome: value } : { state: value === 'broken' ? 'broken' : 'skipped', reason: entryReason.value.trim() })
  if (ok) { recording.value = false; entryReason.value = '' }
}
const remark = ref('')
async function addRemark() {
  const item = detailItem.value, body = remark.value.trim()
  if (item && body && await cases.addRemark(item.caseId, body)) remark.value = ''
}
</script>
<style scoped>
.scenario { position: relative; display: flex; flex-direction: column; gap: 10px; min-height: 100%; color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
.cw-head { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; font-size: 13px; }
.cw-approval { color: var(--fg2-status-success-fg, var(--fg2-text)); }
.cw-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; } .cw-actions--end { justify-content: flex-end; }
.cw-link { padding: 0; border: 0; background: none; color: var(--fg2-accent); font: inherit; text-align: left; cursor: pointer; }
.cw-changed, .cw-removed, .cw-list { margin: 0; padding-left: 18px; font-size: 12px; } .cw-list li { padding: 2px 0; }
.table-scroll { overflow: auto; } table { width: 100%; border-collapse: collapse; font-size: 12px; }
th { color: var(--fg2-muted); font-weight: normal; text-align: left; white-space: nowrap; }
th, td { padding: 7px 8px; border-bottom: 1px solid var(--fg2-line); vertical-align: middle; }
.cw-row--open td { background: var(--fg2-hover, transparent); }
.cw-id { color: var(--fg2-muted); white-space: nowrap; }
.cw-open { padding: 0; border: 0; background: none; color: var(--fg2-text); font: inherit; text-align: left; cursor: pointer; } .cw-open:hover { text-decoration: underline; }
/* a previous result or review of a case to run again: shown muted, never blanked. */
.cw-prev { color: var(--fg2-muted); opacity: 0.6; }
.cw-muted { color: var(--fg2-muted); } .cw-warn { color: var(--fg2-yellow); }
.cw-detail { position: absolute; inset: 0; overflow: auto; padding: 14px; border: 1px solid var(--fg2-line-strong); background: var(--fg2-panel); box-sizing: border-box; z-index: 1; }
.cw-detail-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.cw-detail h4 { margin: 14px 0 6px; font-size: 12.5px; } .cw-detail h5 { margin: 8px 0 4px; font-size: 12px; color: var(--fg2-muted); }
.cw-form { display: flex; flex-direction: column; gap: 8px; }
.cw-form label, .cw-field { display: grid; grid-template-columns: 140px minmax(0, 1fr); gap: 10px; align-items: start; }
.cw-form label > span, .cw-field > span { padding-top: 6px; color: var(--fg2-muted); }
.cw-check input { justify-self: start; margin-top: 8px; }
.cw-record, .cw-remark-new { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 6px; }
.cw-remark-new .ui-textarea, .cw-remark-new textarea { flex: 1; }
.mono { font-family: 'JetBrains Mono', ui-monospace, monospace; }
</style>
